"""Diagnostica della connessione al database — SOLA LETTURA.

    python scripts/check_db.py [percorso/CA.crt]

La DATABASE_URL si digita a schermo spento: non finisce in file, nella
cronologia della shell o negli argomenti del processo. La CA si passa come
argomento o nella variabile d'ambiente SUPABASE_CA_FILE.

Prima istruzione della sessione: SET default_transaction_read_only = on.
E' il server a rifiutare ogni scrittura, non una promessa di questo script.

Verifica: tenant del pooler, TLS verify-full, migrazioni pendenti, colonne
generate di LEADS, conteggi delle tabelle principali.
"""
import getpass
import os
import pathlib
import sys

RADICE = pathlib.Path(__file__).resolve().parent.parent

ca = sys.argv[1] if len(sys.argv) > 1 else os.getenv("SUPABASE_CA_FILE", "")
if not ca:
    sys.exit("Serve la CA: python scripts/check_db.py <percorso/CA.crt> "
             "(oppure SUPABASE_CA_FILE)")
ca = pathlib.Path(ca).expanduser()
if not ca.exists():
    sys.exit(f"CA non trovata: {ca}")

url = getpass.getpass("DATABASE_URL (input nascosto, non viene salvata): ").strip()
if not url.startswith("postgres"):
    sys.exit("Valore non plausibile: atteso postgresql://... Annullato.")
if "postgres." not in url.split("@", 1)[0]:
    sys.exit("L'utente non contiene il tenant del pooler (postgres.<project-ref>). "
             "Senza tenant Supavisor rifiuta con ENOIDENTIFIER. Annullato.")

os.environ["DATABASE_URL"] = url
del url
os.environ["USE_POSTGRES"] = "1"
os.environ.pop("USE_SQLITE", None)
os.environ.pop("PGSSLMODE", None)              # con la CA -> verify-full
os.environ.pop("SUPABASE_DIRECT_DB_HOST", None)
os.environ["SUPABASE_CA_PEM"] = ca.read_text()
os.environ["DEBUG"] = "True"                   # evita i requisiti di produzione
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "setup.settings")

sys.path.insert(0, str(RADICE))
import django  # noqa: E402

django.setup()

from django.conf import settings  # noqa: E402
from django.db import connection  # noqa: E402
from django.db.migrations.executor import MigrationExecutor  # noqa: E402

opt = settings.DATABASES["default"]["OPTIONS"]
print(f"\n  sslmode      = {opt.get('sslmode')}")
print(f"  sslrootcert  = {'presente' if opt.get('sslrootcert') else 'ASSENTE'}")
if opt.get("sslmode") != "verify-full":
    sys.exit("  ATTESO verify-full: configurazione TLS non conforme. Interrotto.")

with connection.cursor() as cur:
    cur.execute("SET default_transaction_read_only = on")
    cur.execute("SET statement_timeout = '20s'")
    cur.execute("SELECT current_user, current_database(), version()")
    utente, db, versione = cur.fetchone()
    print(f"  utente       = {utente}")
    print(f"  database     = {db}")
    print(f"  server       = {versione.split(' on ')[0]}")
    cur.execute("SHOW transaction_read_only")
    print(f"  sola lettura = {cur.fetchone()[0]}")
    cur.execute("""
        SELECT column_name FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = 'LEADS'
          AND is_generated = 'ALWAYS' ORDER BY column_name
    """)
    generate = [r[0] for r in cur.fetchall()]
    print(f"  LEADS generate = {generate or 'nessuna'}")

executor = MigrationExecutor(connection)
plan = executor.migration_plan(executor.loader.graph.leaf_nodes())
print(f"  migrazioni pendenti = {len(plan)}")
for migrazione, _ in plan:
    print(f"      - {migrazione.app_label}.{migrazione.name}")

from dashboard import models as m  # noqa: E402

for nome in ("Soci", "Progetti", "Lead", "Task", "Credenziale", "Partnership",
             "Eventi", "Formazioni", "Candidato", "RecruitmentSessione", "AuditLog"):
    modello = getattr(m, nome, None)
    if modello is None:
        print(f"  {nome:<22} modello assente")
        continue
    try:
        print(f"  {nome:<22} righe = {modello.objects.count()}")
    except Exception as exc:                   # noqa: BLE001
        print(f"  {nome:<22} ERRORE: {type(exc).__name__}: {exc}")

print("\n  Nessuna scrittura effettuata: sessione in sola lettura lato server.")
