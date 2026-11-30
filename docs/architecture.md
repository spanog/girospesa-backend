# Architecture

## System Context

```
┌──────────────────────────────────────────────────────────────────────┐
│                         GiroSpesa                            │
│                                                                      │
│  ┌────────────────────┐           ┌─────────────────────────────┐   │
│  │  lista-spesa-      │  REST API │  lista-spesa-               │   │
│  │  girospesa-webapp/     │ ────────▶ │  girospesa-backend/             │   │
│  │  (Next.js)         │           │  (questo repo — FastAPI)    │   │
│  │                    │           │                             │   │
│  │  Frontend SPA      │ ◀──────── │  /offers  /lists            │   │
│  │  Supabase Auth     │  JSON     │  /lists     /invite         │   │
│  │  Realtime subs     │           │  /push      /users          │   │
│  └────────────────────┘           │  /analytics /admin/...      │   │
│                                   └───────────┬─────────────────┘   │
│                                               │ service role key     │
│                                               ▼                      │
│                                   ┌───────────────────────┐         │
│                                   │       Supabase        │         │
│                                   │  PostgreSQL + Auth     │         │
│                                   │  Storage + RLS         │         │
│                                   └───────────────────────┘         │
│                                                                      │
│  ┌────────────────────────────────────────────────────────────┐     │
│  │  ExtractionService + review flow                          │     │
│  │  Upload flyer → extract → draft offers → confirm          │     │
│  │  Tutto gestito dentro questo backend                      │     │
│  └────────────────────────────────────────────────────────────┘     │
└──────────────────────────────────────────────────────────────────────┘
```

Il frontend web usa Supabase Auth con `@supabase/ssr`: browser, proxy Next.js e Server Components condividono la sessione tramite i cookie SSR di Supabase, mentre le chiamate autenticate a questo backend inoltrano sempre il token accesso Supabase in `Authorization: Bearer <token>`. Android/iOS dovranno seguire lo stesso contratto bearer. Il backend valida i bearer token utente esclusivamente tramite le signing keys/JWKS di Supabase e usa `SUPABASE_SECRET_KEY` per tutte le operazioni server-side privilegiate su Auth, Database e Storage. Non esiste più un cookie sessione backend per auth applicativa o stream SSE.

---

## Extraction providers

`ExtractionService` seleziona il provider tramite `LLM_PROVIDER`. Gemini invia i documenti
alle API Google; Ollama rasterizza i PDF per pagina e invia le immagini al server locale.
Entrambi rispettano `ExtractionProvider`, inclusi progressi, checkpoint persistiti e ripresa
dal chunk fallito. `OllamaClient` contiene il trasporto HTTP e valida il JSON completo, mentre
`OllamaProvider` gestisce pagine e callback. Normalizzazione, salvataggio offerte e crop restano
nel workflow applicativo esistente.

## Project Structure

```
girospesa-backend/
├── main.py                   # Entry point FastAPI: app, CORS, tutti i router
├── requirements.txt
├── docker-compose.yml        # Stack locale legacy/non ufficiale (tenuto solo come riferimento)
├── .env.example
│
├── api/routers/              # Endpoint HTTP organizzati per dominio
│   ├── users.py              # Profilo utente (Comune + raggio), avatar, eliminazione account
│   ├── lists.py              # CRUD lista spesa, gestione items, freshness offerte
│   ├── offers.py             # Offerte attive, ricerca e filtri
│   ├── flyers.py             # Upload volantini, listing volantini pubblici
│   ├── supermarkets.py       # Directory supermercati (pubblica)
│   ├── lists.py              # Lista singola + condivisione via inviti email
│   ├── push.py               # Iscrizioni Web Push/native
│   ├── purchases.py          # Storico acquisti, tracking risparmio
│   ├── analytics.py          # Analytics B2B anonimizzata (API key auth)
│   ├── contact_requests.py   # Contatti pubblici, bug report, collaborazione, volantini mancanti
│
├── core/                     # Infrastruttura condivisa
│   ├── config.py             # Pydantic settings da .env
│   ├── auth.py               # Verifica JWT Supabase, check ruolo admin
│   └── database.py           # Singleton client Supabase
│
├── services/                 # Logica di business
│   ├── deal_freshness.py     # Classifica freshness offerte in lista (fresh/expired/price_changed)
│   ├── flyer_cleanup.py      # Eliminazione notturna volantini scaduti (APScheduler, midnight Europe/Rome)
│   ├── purchased_items_cleanup.py # Rimozione notturna item già acquistati da liste spesa
│   └── push_notify.py        # Invio Web Push con VAPID
│
├── utils/
│
└── tests/
    ├── unit/                 # Test unitari (nessuna infrastruttura)
    ├── integration/          # Test di integrazione (richiede `supabase start`)
    └── performance/          # Benchmark DB e upload
```

---

## Coordinate immagini

`BoundingBox` è un value object privo di dipendenze infrastrutturali: valida coordinate normalizzate e rende espliciti assi X/Y. La normalizzazione produce array X/Y versione 2. Il confine di persistenza interpreta anche le righe versione 1 senza modificarle. Ritaglio e lettore condividono la convenzione X/Y; il lettore riceve sempre coordinate canoniche dall’API.

## Concorrenza delle richieste

Lo storico notifiche usa `NotificationInboxReader`, composto in `core/notification_inbox.py` e posseduto da `app.state`. Il repository restituisce un digest ordinato degli ID e delle versioni PostgreSQL `xmin`, limitato all'utente autenticato: ogni polling esegue questa query, ma non trasferisce nuovamente titoli, corpi e dati se invariati. Il digest serve solo per coerenza della cache, non per autorizzazione. Una revisione viene acquisita prima della lettura completa: una scrittura concorrente viene rilevata dalla richiesta seguente, senza attribuire a uno storico vecchio una revisione più recente.

La cache LRU è separata per utente e processo, protetta da lock e restituisce copie dei dati. Limiti: 64 utenti, 4 MiB di payload JSON equivalenti complessivi, scadenza fissa di 300 secondi; l'occupazione Python effettiva è superiore al peso JSON. Sedici lock applicativi accorpano richieste concorrenti senza un dizionario illimitato di lock. Riavvio, scadenza, espulsione o modifica causano una nuova lettura completa; un errore di revisione non serve dati potenzialmente obsoleti. Senza PostgreSQL diretto si usa il percorso precedente senza cache. La query di revisione continua a leggere le versioni delle righe nel database: riduce il trasferimento, non elimina le query o il relativo costo CPU.

Le route iniziali che usano client Supabase e PostgreSQL sincroni sono handler `def`: FastAPI li esegue nel proprio thread pool. Le dipendenze auth asincrone spostano verifica JWT/JWKS e caricamento del profilo nel thread pool, preservando gli stessi controlli. Streaming SSE rimane asincrono.

`PostgresConnectionPool` riceve una factory e una capacità esplicite. Inizializza un solo `ThreadedConnectionPool` sotto lock e limita i checkout con un semaforo: un worker attende capacità anziché ricevere un errore di esaurimento del pool. Connessioni e slot vengono restituiti anche quando una query fallisce. Il limite rimane cinque connessioni per processo.

L’endpoint membri verifica prima l’appartenenza alla lista. Con accesso PostgreSQL diretto, il repository unisce `list_members`, `user_profiles` e `auth.users` in un’unica query limitata alla lista autorizzata. Il fallback Supabase resta disponibile per ambienti senza `DB_DSN`; nessun dato auth viene esposto a utenti esterni alla lista.

Il trasporto PostgREST sincrono usa un pool HTTP/1.1 condiviso tra i worker. Questo evita di condividere lo stato di errore degli stream HTTP/2 osservato durante la verifica iPhone; una connessione interrotta viene eliminata dal pool HTTP. La configurazione conserva timeout, header di schema e credenziali originali e la verifica TLS resta attiva. Nessun retry automatico delle mutazioni viene aggiunto.
