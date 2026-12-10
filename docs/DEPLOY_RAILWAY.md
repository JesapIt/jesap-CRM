# Deploy su Railway — procedura operativa

Documento sanificato: nessun segreto, nessun host reale, nessun identificativo
di progetto. I valori fra `<...>` si leggono dalla dashboard o dal gestore di
segreti e si incollano a mano.

## Come funziona

Railway osserva un branch del repository ufficiale e ricostruisce il servizio a
ogni push su quel branch. **Il merge su `main` e' il deploy.** La
configurazione sta in `railway.json`:

- build `NIXPACKS`, `python manage.py collectstatic --noinput`
- `preDeployCommand: python manage.py migrate --noinput` — le migrazioni girano
  prima di ogni avvio, quindi un `makemigrations` dimenticato arriva in
  produzione come errore di deploy, non come 500 a runtime
- start `gunicorn setup.wsgi --bind 0.0.0.0:$PORT --workers 2 --timeout 120`
- nessun `Procfile`: e' stato rimosso, `railway.json` e' l'unica fonte

## Variabili d'ambiente

`setup/settings.py` e' fail-safe: il valore assente e' sempre il piu'
restrittivo. Nessuna variabile va messa nel repository.

### Database

| Variabile | Valore | Nota |
|---|---|---|
| `DATABASE_URL` | `postgresql://postgres.<project-ref>:<password>@<pooler-host>:5432/postgres` | **L'utente deve contenere il tenant** `postgres.<project-ref>`: senza, Supavisor rifiuta con `ENOIDENTIFIER: no tenant identifier provided` |
| `USE_POSTGRES` | `1` | |
| `USE_SQLITE` | **non deve esistere** | con `DEBUG=False` l'avvio si interrompe: e' un presidio voluto |
| `SUPABASE_DIRECT_DB_HOST` | **non impostare** | se presente, riscrive l'host della `DATABASE_URL` e scavalca il pooler |

### TLS

| Variabile | Valore | Nota |
|---|---|---|
| `SUPABASE_CA_PEM` | il certificato CA, PEM multiriga, righe `BEGIN`/`END` incluse | quando e' valorizzata, `settings.py` scrive la CA a runtime e porta `sslmode` a `verify-full` |
| `PGSSLMODE` | **non impostare** | `settings.py` legge `os.getenv("PGSSLMODE", "verify-full")`: impostarla a `require` **declassa la verifica del certificato in silenzio**, senza errori nei log |

Verifica dopo il deploy, nei Deploy Logs: `[settings:tls] ... sslmode=verify-full`.
Se compare `SUPABASE_CA_PEM presente ma non in formato PEM: ignorata`, il
certificato e' stato incollato troncato.

### Django

| Variabile | Valore |
|---|---|
| `DEBUG` | `False` |
| `SECRET_KEY` | obbligatoria con `DEBUG=False`. Ruotarla invalida sessioni, token di reset password e link firmati di verifica email |
| `ALLOWED_HOSTS` | CSV dei domini; `healthcheck.railway.app` lo aggiunge il codice |
| `CSRF_TRUSTED_ORIGINS` | CSV **con schema**: `https://...` |
| `SITE_URL` | URL pubblica senza slash finale. **E' la base dei link di verifica email**: se manca, il default e' `http://localhost:8000` e le email arrivano con link inutilizzabili |
| `LOG_LEVEL` | `INFO` |

### Controllo accessi

| Variabile | Valore | Nota |
|---|---|---|
| `REGISTRAZIONI_APERTE` | `False` | default `False` anche se assente |
| `SOCI_SOSPESI` | CSV di matricole | confronto sulla chiave primaria di `SOCI`. Blocco **solo applicativo**: nessun record storico viene cancellato |
| `ACCESSO_EMERGENZA_USERNAMES` | vuota in regime normale | superuser ammessi senza essere soci. Va valorizzata **prima** di attivare il controllo, come via di rientro, e **svuotata** appena l'accesso ordinario funziona |

### Email

| Variabile | Valore | Nota |
|---|---|---|
| `RESEND_API_KEY` | chiave con permesso di invio | **senza, il backend e' la console**: nessuna email parte e nessun account puo' confermare la casella |
| `DEFAULT_FROM_EMAIL` | `Nome <indirizzo@dominio-verificato>` | il dominio deve essere verificato sul provider, sottodomini compresi: un mittente su un dominio non verificato viene rifiutato |

### Opzionali

`CREDENTIALS_ENCRYPTION_KEY` (area Credenziali, Fernet), `RECRUITMENT_WEBHOOK_TOKEN`
(webhook candidature, deve coincidere con la Script Property `CRM_TOKEN`),
`RECRUITMENT_FROM_EMAIL`, `RECRUITMENT_REPLY_TO`.

Non servono su Railway: `SUPABASE_URL`, `SUPABASE_SERVICE_KEY`,
`GOOGLE_CREDS_PATH` — li usa solo `sync/soci_sync.py`, che gira in locale.

## Rilascio senza finestre di esposizione

Problema: cambiare le variabili fa ripartire il deploy **del codice che sta su
`main` in quel momento**. Se il codice nuovo non e' ancora stato unito, il
redeploy mette online il codice vecchio con la configurazione nuova.

Soluzione: si sposta il bersaglio del deploy **prima** di toccare le variabili.

1. **Backup.** Variables -> Raw Editor -> copia tutto in un file locale
   `chmod 600` fuori dal repository. E' il rollback della configurazione.
2. **Isolamento.** Settings -> Source -> Branch: dal branch di default al
   branch del rilascio. Se c'e' un interruttore per i deploy automatici,
   disattivarlo e lanciare il deploy a mano dopo il passo 3.
3. **Variabili.** Raw Editor, blocco completo, **un solo salvataggio**: un solo
   redeploy, del branch nuovo. Codice e configurazione entrano insieme.
4. **Validazione.** Nei log: engine `postgresql`, `sslmode=verify-full`,
   backend email atteso con `<SET>` sulla chiave. Nessun valore in chiaro.
5. **Smoke test.** Vedi sotto.
6. **Merge** della Pull Request. Railway osserva il branch, quindi il merge non
   provoca riavvii.
7. **Rientro.** Settings -> Source -> Branch di nuovo sul branch di default, poi
   riattivare l'autodeploy.

Non usare mai un deploy che fallisce come misura di sicurezza: non e' un
controllo, e' un incidente di cui si spera l'esito.

## Smoke test

- home -> `302` verso `/login/`
- login di un superuser in `ACCESSO_EMERGENZA_USERNAMES` -> entra, `WARNING` nei log
- account senza casella confermata -> `/verifica-email/`
- richiesta del link di verifica -> email effettivamente ricevuta
- `/admin/` da account non autorizzato -> negato
- pagina di registrazione -> registrazioni chiuse
- header di risposta: `strict-transport-security`, `x-frame-options: DENY`,
  `x-content-type-options: nosniff`

## Rollback

| Cosa | Come |
|---|---|
| Configurazione | reincollare il backup del passo 1 nel Raw Editor |
| Codice | Deployments -> Redeploy del deployment precedente; oppure Branch sul branch precedente; dopo il merge, `git revert` del merge commit |
| Database | non viene toccato: il rilascio non introduce migrazioni ne' modifiche di schema |
| Rientro in caso di email non funzionante | `ACCESSO_EMERGENZA_USERNAMES` |

## Diagnostica

```bash
python scripts/check_db.py     # connessione, tenant, TLS, migrazioni, conteggi — sola lettura
python scripts/check_tls.py    # TLS lato client: CA valida accettata, CA non valida rifiutata
```

Entrambi chiedono la `DATABASE_URL` con input nascosto e non la salvano.
