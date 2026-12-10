# Accesso amministrativo di emergenza

Il CRM richiede, per **ogni** richiesta autenticata, due condizioni insieme:

1. indirizzo `@jesap.it` di cui l'utente ha dimostrato il possesso;
2. presenza nel registro `SOCI` con `STATUS='Associato'` e matricola non
   sospesa.

La regola vale anche per `is_staff`, `is_superuser` e per `/admin/`. Di
conseguenza **è possibile restare chiusi fuori dal proprio CRM**: per esempio
se il registro `SOCI` non è leggibile (il controllo è fail-closed), se il
`STATUS` dell'amministratore viene cambiato per errore nel foglio, o se la sua
matricola finisce in `SOCI_SOSPESI`.

## Come si apre l'accesso di emergenza

Una sola variabile d'ambiente, su Railway:

```
ACCESSO_EMERGENZA_USERNAMES=<username>
```

Valgono entrambe le condizioni, non una sola:

- l'account deve essere **superuser** (`is_superuser=True`);
- l'account deve essere **attivo** (`is_active=True`);
- il suo `username` deve essere elencato nella variabile (CSV). Il confronto
  **ignora le maiuscole** su entrambi i lati, coerentemente con
  l'autenticazione, che cerca l'utente con `username__iexact`.

Un utente elencato ma non superuser **non** ottiene nulla. Un superuser non
elencato **non** ottiene nulla. Un account disattivato **non** ottiene nulla.
Il confronto è sull'intero username: nessun match parziale. Il default è
vuoto: nessuna eccezione attiva.

Se esistono **due account che differiscono solo per le maiuscole**, l'identità
è ambigua e l'accesso di emergenza viene **negato a entrambi**, con un
`WARNING` nei log: non si indovina quale autorizzare. Lo stesso vale se il
registro utenti non è leggibile.

## Tracciamento

Ogni utilizzo scrive una riga a livello `WARNING` nei log Railway:

```
WARNING dashboard.accesso: accesso di emergenza usato da un superuser
```

L'esito del controllo per quell'utente diventa `accesso_emergenza`, non `ok`:
è distinguibile nel report `manage.py accessi`.

## Regole d'uso

1. La variabile si imposta **solo** per il tempo necessario e si rimuove subito
   dopo, con un redeploy.
2. Non va usata per dare accesso a chi non è socio: serve a rientrare per
   correggere la configurazione, non a scavalcare il registro.
3. Prima di usarla, verificare se il problema è il registro: `manage.py accessi`
   mostra il motivo di diniego per ogni utente, in sola lettura.
4. L'alternativa senza eccezioni, se si ha accesso al database, è correggere
   `STATUS` nel registro ufficiale (foglio SOCI) e lasciare che il controllo
   riapra l'accesso da sé.

## Cosa NON è un accesso di emergenza

- `is_staff` / `is_superuser` da soli: non bypassano nulla.
- Una sessione già aperta: viene chiusa alla prima richiesta successiva alla
  revoca.
- Il solo dominio `@jesap.it`: senza la conferma del possesso della casella
  l'accesso è confinato alla pagina di verifica.
- L'endpoint API del recruitment: accetta solo il token condiviso, e una
  sessione di un utente revocato riceve `403`.
