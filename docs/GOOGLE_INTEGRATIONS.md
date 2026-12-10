# Integrazioni Google — architettura, trigger, proprieta', problemi noti

Nessun identificativo di foglio, nessuna chiave, nessun endpoint reale in questo
documento. Gli Sheet ID vivono nel codice degli script; le credenziali vivono
nelle Script Properties di Apps Script e nelle variabili Railway.

## Quadro

| Integrazione | File | Sorgente | Destinazione | Direzione | Trigger | Frequenza | Credenziali |
|---|---|---|---|---|---|---|---|
| SOCI | `integrations/sheets_supabase_sync/Code.gs` | tab `Soci total` | tabella `SOCI` | bidirezionale | `onSheetEdit`, `onSheetChange`, `doPost` | a evento | Script Props `SUPABASE_URL`, `SUPABASE_KEY`, `WEBHOOK_SECRET` |
| PARTNERSHIP | `integrations/sheets_supabase_sync/PartnershipCode.gs` | tab `Partnership` | tabella `PARTNERSHIP` | bidirezionale, con `POST`/`PATCH`/**`DELETE`** | `onPartnershipEdit`, `onPartnershipChange`, `doPost` | a evento | come sopra |
| Link partnership | `integrations/sheets_supabase_sync/CopyHyperlinksToDB.gs` | tab `Partnership Non Finalizzate` | tab `Partnership` | foglio -> foglio | manuale | on demand | solo Sheets |
| Candidature | `integrations/recruitment_form_sync/RecruitmentSync.gs` | tab risposte del Form | `POST /recruitment/api/candidature/` | foglio -> CRM | `syncNuoveCandidature` | **ogni 5 minuti** | Script Prop `CRM_TOKEN` = `RECRUITMENT_WEBHOOK_TOKEN` su Railway |
| SOCI (variante locale) | `sync/soci_sync.py`, `sync/soci_apps_script.js` | tab **`SOCI`** | tabella `SOCI` | bidirezionale | manuale | on demand | `SUPABASE_URL`, `SUPABASE_SERVICE_KEY`, `GOOGLE_CREDS_PATH` |

Nessuna integrazione Google Drive diretta: l'unico accesso a Drive e' implicito,
attraverso il service account usato da `gspread` in `sync/soci_sync.py`.

`PROGETTI`, `LEADS`, `PROFITTI` e i dati di soddisfazione cliente **non hanno
sincronizzazione automatica**: si modificano dal CRM o a mano nel foglio.

## Problemi noti

### 1. Due sincronizzazioni SOCI che puntano a tab diversi

`integrations/.../Code.gs` usa il tab `Soci total`; `sync/soci_sync.py` e
`sync/soci_apps_script.js` usano il tab `SOCI`. Sono lo stesso foglio. Una
delle due e' obsoleta e va eliminata, altrimenti chi arriva sul progetto non
puo' sapere quale sia la fonte di verita'. **Da decidere prima di riattivare
qualunque sync.**

### 2. Le Script Properties puntano al progetto Supabase vecchio

Gli script leggono `SUPABASE_URL` e `SUPABASE_KEY` dalle Script Properties, non
dal codice: nessun project ref e' scritto nei file. Dopo la migrazione del
database quelle proprieta' vanno aggiornate, altrimenti gli script scrivono
verso un progetto che non esiste piu' — o, peggio, verso uno ripristinato.

### 3. `RECRUITMENT_WEBHOOK_TOKEN` non configurata

Il trigger `syncNuoveCandidature` gira ogni 5 minuti e chiama il CRM con
`Authorization: Bearer <CRM_TOKEN>`. Se la variabile non e' configurata su
Railway, ogni ciclo riceve un rifiuto. I due valori vanno cambiati **nello
stesso istante**: il token e' condiviso, non negoziato.

### 4. Area Credenziali non attiva

`CREDENTIALS_ENCRYPTION_KEY` non e' configurata, quindi l'area Credenziali non
funziona. Finche' la tabella e' vuota, generare la chiave non comporta
migrazioni di dati. Dopo il primo record, cambiarla richiede di tenere la
vecchia chiave in coda per poter decifrare lo storico.

### 5. Dati nel foglio, non nel codice

Matricola duplicata nel foglio soci (il database e' univoco, quindi un blocco
per chiave primaria non puo' colpire la persona sbagliata), `#REF!` in PROFITTI,
discrepanza sulla soddisfazione cliente, aggiornamenti progetti sospesi. Nessuno
di questi e' un problema di codice.

## Riattivazione in sicurezza

Ordine obbligatorio per ogni script bidirezionale:

1. **Disattivare i trigger** (Apps Script -> Trigger -> elimina) *prima* di
   toccare le proprieta'. Un `onEdit` attivo durante la riconfigurazione
   scrive con i parametri vecchi.
2. Aggiornare le Script Properties.
3. **Confronto a vuoto**: leggere da entrambi i lati e confrontare i conteggi
   e qualche riga campione, senza scrivere. Per PARTNERSHIP e' indispensabile:
   lo script esegue `DELETE`, e una riga assente da un lato puo' essere
   interpretata come cancellazione da propagare.
4. Riattivare un solo trigger, osservare un ciclo, poi gli altri.

Non riattivare nulla con il foglio e il database in disaccordo.
