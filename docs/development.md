# Sviluppo e distribuzione

## Ambiente

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -e '.[gui,dev,bundle]'
.venv/bin/python -m pytest -q
.venv/bin/ruff check src tests tools
.venv/bin/ruff format --check src tests tools
```

Le prove usano home temporanee e sostituti dei comandi che cambiano la sessione. I test dello specchio richiedono rsync reale. I test GUI usano PySide6 con `QT_QPA_PLATFORM=offscreen`: verificano la finestra alle dimensioni normale e minima, i flussi e i callback, senza aprire finestre sul desktop. I test restic reali richiedono restic. I test che dipendono da strumenti assenti vengono indicati come saltati.

Per creare distribuzioni Python:

```sh
.venv/bin/python -m pip install build
.venv/bin/python -m build
```

## Eseguibile portatile

```sh
tools/build-portable.sh            # in un container AlmaLinux 9 (podman o docker)
tools/build-portable.sh --native   # con il Python del sistema, in .venv-build-<versione>
./dist/distrohopper --version
```

Il risultato è un ELF unico, con Python, Qt, font, tabelle, traduzioni e logo inclusi. Entrambe le modalità finiscono con `tools/smoke_bundle.py`, che avvia CLI, helper e GUI fuori schermo con una home isolata e lancia gli strumenti di sistema dall'eseguibile (`distrohopper --check-tools`).

PyInstaller avvia il programma con `LD_LIBRARY_PATH` sulle librerie incluse e `QT_PLUGIN_PATH` sui plugin Qt inclusi. `distrohopper.core.frozen` restituisce l'ambiente del sistema ai programmi avviati da DistroHOPper: altrimenti `findmnt`, `lsblk`, `ssh`, `gpg` o `plasmashell` caricherebbero le librerie di AlmaLinux 9. `--check-tools` va eseguito anche sul sistema di destinazione: nel container della build librerie incluse e di sistema coincidono, quindi lì il controllo non può fallire.

PyInstaller non include glibc: l'eseguibile funziona sui sistemi con glibc pari o successiva a quella della build. Per questo la modalità predefinita costruisce in AlmaLinux 9 (glibc 2.34, il minimo richiesto da PySide6 6.12 su x86_64). Funziona anche sui sistemi immutabili, perché usa podman senza installare pacchetti nel sistema; il container monta la cartella del progetto senza rietichettarla (`--security-opt label=disable`) e lascia i file di `dist/` e `build/` all'utente. L'immagine si cambia con `DISTROHOPPER_BUILD_IMAGE`. La cache di pip e dnf sta in `~/.cache/distrohopper-build`.

La modalità `--native` crea un ambiente per ogni versione di Python (`.venv-build-3.15`, per esempio): un ambiente creato da un altro Python, come quello di un editor in Flatpak, non vede i suoi pacchetti dal terminale dell'host. `DISTROHOPPER_PYTHON` sceglie l'interprete.

Gli strumenti esterni indicati nel README non vengono incorporati automaticamente. Per copiare un restic già verificato nel pacchetto, imposta `DISTROHOPPER_RESTIC=/percorso/restic` durante la build. Il programma lo cerca tra le risorse incluse.

La prova del pacchetto usa una home isolata e avvia CLI e GUI fuori schermo. Controlla l'avvio e termina il processo GUI dall'esterno; la chiusura cooperativa è verificata dai test dei sorgenti.

Il file `packaging/distrohopper.desktop` è il modello per chi installa il programma nel sistema; l'icona è `src/distrohopper/data/distrohopper.svg`, da installare come `hicolor/scalable/apps/distrohopper.svg`. Per l'utente basta `distrohopper menu install`, che scrive voce e icona in `~/.local/share` e avvia la copia del programma in uso, anche portatile.

## Logo e identità

Il marchio è un cartello stradale di indicazione, verde con bordo bianco interno come la barra laterale dell'app, con un salto da una piattaforma all'altra: il passaggio da una distribuzione alla successiva. Il nome si scrive DistroHOPper, in Overpass Bold. `tools/brand.py` rigenera l'icona dell'app e i marchi del README in `docs/assets`, con il testo convertito in tracciati; richiede gli extra `dev` (fonttools e uharfbuzz). Sotto i 28 pixel l'app usa una variante senza bordo interno, più leggibile.

## Controllo visivo

`tools/preview.py` produce screenshot con dati fittizi, senza rilevare il sistema reale:

```sh
.venv/bin/python tools/preview.py      # inglese
.venv/bin/python tools/preview.py it   # italiano
```

## Traduzioni

Ogni testo dell'interfaccia passa da `_()` o `ngettext()`. Dopo aver aggiunto o cambiato testi:

```sh
python3 tools/i18n.py check it     # elenca le stringhe senza traduzione
python3 tools/i18n.py update it    # le aggiunge vuote a it.po, da tradurre con un editor PO
```

`tests/test_i18n.py` fallisce se una stringa non è tradotta o se una traduzione cambia i segnaposto `{...}`.

Le immagini sono in `screenshots/`, esclusa da Git. Gli screenshot verificano il rendering Qt fuori schermo; non sostituiscono le prove in una sessione KDE o GNOME reale, con polkit, portachiavi e ridimensionamento del desktop.
