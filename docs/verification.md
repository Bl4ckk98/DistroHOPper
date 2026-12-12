# Verifiche del 12 dicembre 2026

La suite completa della versione recuperata e completata ha eseguito **46 test con esito positivo, senza test saltati**, in 51,65 secondi. Ambiente principale: Python 3.14, PySide6 6.12, restic 0.20 e rsync reale dell'host.

Il checkout viene lavorato da un ambiente Flatpak: per i test combinati è stato usato un adattatore locale di prova che esegue soltanto rsync sull'host, con file temporanei in una cartella condivisa. La suite del motore è stata eseguita anche direttamente sull'host con Python 3.15. Non occorre l'adattatore in un normale ambiente Linux con rsync installato.

## Comportamenti esercitati

- Copia a specchio, aggiornamento incrementale, esclusione delle cache, cifratura delle chiavi, anteprima, ripristino su una seconda home fittizia e annullamento.
- Conservazione degli attributi utente e degli hardlink nello specchio.
- Tre copie restic successive con conservazione di due versioni, mantenimento di una categoria invariata referenziata da manifest successivi, verifica del 100% del repository e ripristino.
- Trasferimento TLS su loopback, rifiuto del codice sbagliato e ripristino dei dati ricevuti.
- Annullamento di processi silenziosi, timeout, pulizia degli snapshot dopo interruzione e protezione degli originali quando un annullamento non riesce.
- Avvio delle sette pagine GUI nei temi chiaro e scuro, a 1180 × 780 e 900 × 600, e flusso grafico di copia, anteprima, ripristino e annullamento.
- Chiusura della finestra con un worker attivo e fallimento della pianificazione senza perdere l'esito della copia riuscita.
- Validazione dell'helper su radici di prova, con comandi amministrativi simulati.

## Pacchetti e controlli statici

Sono state costruite distribuzione sorgente, wheel Python ed ELF portatile con restic incluso. L'ELF è stato controllato con `tools/smoke_bundle.py`: CLI, avvio dell'helper su radice fittizia con rifiuto di un'operazione sconosciuta e avvio della GUI fuori schermo. La prova del pacchetto termina la GUI dall'esterno; il test dei sorgenti esercita la chiusura cooperativa.

`ruff check`, `ruff format --check`, `git diff --check` e il controllo sintattico dello script di build sono riusciti. Sono stati controllati i link delle guide e il contenuto dei pacchetti sorgente e wheel. È stato aggiunto un workflow CI, non ancora eseguito sul servizio remoto.

Sono stati generati screenshot Qt con dati fittizi nei due temi e nelle due dimensioni. Il controllo visivo diretto ha riguardato panoramica, selezione e pianificazioni; le altre pagine sono coperte dal rendering automatico, non da una sessione manuale sul desktop reale.

## Cosa queste prove non dimostrano

Non è stata eseguita una migrazione reale fra distribuzioni, né una prova con due computer fisici. Richieste polkit, portachiavi reale, installazioni di pacchetti, timer effettivi, riconfigurazione del desktop e snapshot btrfs amministrativi restano da validare in un ambiente dedicato. L'ELF locale è stato costruito con glibc 2.44; non è un binario compatibile automaticamente con distribuzioni più vecchie. La versione resta `3.0.0.dev0`.

## Seconda verifica, 12 dicembre 2026

Revisione del lavoro precedente, aggiunta della traduzione italiana e delle impostazioni di desktop e sistema mancanti.

- Ambiente Flatpak con Python 3.14 e PySide6 6.12: **52 test superati, 6 saltati** perché richiedono rsync (5) o restic (1).
- Host con Python 3.15 e rsync reale, senza PySide6: **51 test superati, 2 saltati** (la suite GUI e restic).
- Unendo i due ambienti, l'unico codice non eseguito è il test end-to-end restic e il flusso GUI che richiede rsync: restic non era disponibile in nessuno dei due ambienti in questa sessione.
- `ruff check`, `ruff format --check`, `git diff --check` e `tools/i18n.py check it` senza errori.
- Controllo visivo degli screenshot in italiano, chiaro e scuro, a 1180 × 780 e 900 × 600: testi entro i propri spazi, menu a tendina aperto come elenco di 12 righe con barra di scorrimento.

La migrazione delle impostazioni del desktop è provata su home fittizie con file reali di KDE Plasma, GNOME, Xfce e Hyprland; non è una prova su una sessione grafica reale. Layout di tastiera, immagine dell'utente e file del login grafico sono verificati sull'helper con radice fittizia: `localectl` e la scrittura in `/var/lib/AccountsService` reali restano da provare su un sistema di prova.

## Terza verifica: DistroHOPper, build e AppImage

- Ambiente Flatpak con PySide6: **62 test superati, 7 saltati** (rsync e restic assenti).
- Host con rsync reale: **62 test superati, 2 saltati** (suite GUI senza PySide6 e restic assente). Comprende lo scenario Nextcloud in AppImage spostato da `/var/home/anna` a `/home/anna`: eseguibile, account, cartella sincronizzata con il suo database, avvio automatico e voce di menu tornano, con i percorsi aggiornati.
- Build portatile con `tools/build-portable.sh` eseguita sull'host Bazzite con podman, in AlmaLinux 9: ELF di 58 MB; dentro il container la prova avvia CLI, helper e GUI fuori schermo come utente normale. Lo stesso ELF supera la prova anche sull'host.
- `ruff check`, `ruff format --check`, `git diff --check` e catalogo italiano completo.

Restano non provati: il ripristino restic end-to-end (restic assente), l'avvio di un'AppImage vera dopo l'installazione di FUSE 2, l'eseguibile su altre distribuzioni oltre a Bazzite e AlmaLinux 9.

## Quarta verifica: dischi dall'eseguibile e cartelle ad albero

- Guasto riprodotto sull'host Bazzite: dentro l'eseguibile `LD_LIBRARY_PATH` puntava alle librerie incluse e `findmnt` falliva con `version MOUNT_2_41 not found`, quindi nessun disco compariva. Dopo la correzione `dist/distrohopper --check-tools` avvia findmnt, lsblk, rsync, ssh, gpg, openssl, systemctl e flatpak sull'host senza errori.
- Sandbox: **69 test superati, 8 saltati** (rsync e restic). Host: **69 superati, 3 saltati** (GUI senza PySide6 e restic), compresa copia e ripristino con rsync di una sola sottocartella di Documenti più i suoi file diretti.
- Build in AlmaLinux 9 con podman sull'host: riuscita, prova del pacchetto superata nel container e sull'host.
