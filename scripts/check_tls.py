"""Verifica del TLS LATO CLIENT verso il database — SOLA LETTURA.

    python scripts/check_tls.py [percorso/CA.crt]

Con un connection pooler, `pg_stat_ssl` descrive la tratta pooler->PostgreSQL,
a valle del pooler: puo' riportare ssl=false mentre il canale del client e'
cifrato. Qui si legge PQsslInUse, che riguarda la connessione reale.

Prova in due tempi:
  1. CA corretta   -> deve RIUSCIRE
  2. CA non valida -> deve FALLIRE
Il secondo passo e' la prova che verify-full stia davvero verificando il
certificato: se la CA venisse ignorata, riuscirebbe anche con quella finta.
"""
import getpass
import os
import pathlib
import sys
import tempfile

ca = sys.argv[1] if len(sys.argv) > 1 else os.getenv("SUPABASE_CA_FILE", "")
if not ca:
    sys.exit("Serve la CA: python scripts/check_tls.py <percorso/CA.crt> "
             "(oppure SUPABASE_CA_FILE)")
CA = pathlib.Path(ca).expanduser()
if not CA.exists():
    sys.exit(f"CA non trovata: {CA}")

url = getpass.getpass("DATABASE_URL (input nascosto, non viene salvata): ").strip()
if not url.startswith("postgres"):
    sys.exit("Valore non plausibile: atteso postgresql://... Annullato.")
if "postgres." not in url.split("@", 1)[0]:
    sys.exit("L'utente non contiene il tenant del pooler. Annullato.")

import psycopg  # noqa: E402

base = url
del url


def connetti(percorso_ca, etichetta):
    print(f"\n=== {etichetta} ===")
    sep = "&" if "?" in base else "?"
    dsn = f"{base}{sep}sslmode=verify-full&sslrootcert={percorso_ca}"
    try:
        conn = psycopg.connect(dsn, connect_timeout=15)
    except Exception as exc:                   # noqa: BLE001
        print(f"  connessione RIFIUTATA -> {type(exc).__name__}")
        primo = str(exc).strip().splitlines()[0] if str(exc).strip() else ""
        print(f"  motivo: {primo[:160]}")
        return False
    with conn:
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute("SET default_transaction_read_only = on")
            cur.execute("SELECT current_user")
            utente = cur.fetchone()[0]
        print(f"  TLS in uso (PQsslInUse) : {conn.pgconn.ssl_in_use}")
        print(f"  sslmode richiesto       : verify-full")
        print(f"  utente                  : {utente}")
        with conn.cursor() as cur:
            cur.execute("SELECT ssl FROM pg_stat_ssl WHERE pid = pg_backend_pid()")
            riga = cur.fetchone()
            print(f"  pg_stat_ssl.ssl         : {riga[0] if riga else 'nessuna riga'}"
                  "   <- tratta pooler->PostgreSQL, non quella del client")
    return True


ok_vera = connetti(CA, "1. CA corretta (atteso: riuscita, TLS attivo)")

finta = pathlib.Path(tempfile.gettempdir()) / "ca-non-valida-check-tls.crt"
finta.write_text("-----BEGIN CERTIFICATE-----\nnon-un-certificato\n"
                 "-----END CERTIFICATE-----\n")
ok_finta = connetti(finta, "2. CA non valida (atteso: rifiuto)")
finta.unlink(missing_ok=True)

print("\n=== ESITO ===")
if ok_vera and not ok_finta:
    print("  TLS lato client verificato: il certificato del server viene validato")
    print("  contro la CA. Con una CA non valida la connessione non si apre.")
    sys.exit(0)
if ok_vera and ok_finta:
    print("  ANOMALIA: la connessione riesce anche con una CA non valida.")
    print("  La verifica del certificato NON e' effettiva.")
    sys.exit(2)
print("  La connessione con la CA corretta non si e' stabilita: controllare")
print("  DATABASE_URL e CA.")
sys.exit(1)
