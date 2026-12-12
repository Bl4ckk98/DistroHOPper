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
./tools/build-portable.sh
./dist/migrazione-linux --version
./dist/migrazione-linux
.venv/bin/python tools/smoke_bundle.py
```

Il comando usa l'ambiente `.venv` o il Python indicato con `MIGRAZIONE_PYTHON`. Produce un ELF unico, con Python, GUI, font e tabelle inclusi. Deve essere costruito su una distribuzione con glibc non più recente di quelle da supportare: PyInstaller non include glibc. La build locale usa x86_64 e glibc 2.44; per sistemi più vecchi occorre ricostruire in un ambiente compatibile oppure installare dai sorgenti. Qt richiede almeno glibc 2.34. Verifica la compatibilità concreta sui sistemi di destinazione.

Gli strumenti esterni indicati nel README non vengono incorporati automaticamente. Per copiare un restic già verificato nel pacchetto, imposta `MIGRAZIONE_RESTIC=/percorso/restic` durante la build. Il programma lo cerca tra le risorse incluse.

La prova del pacchetto usa una home isolata e avvia CLI e GUI fuori schermo. Controlla l'avvio e termina il processo GUI dall'esterno; la chiusura cooperativa è verificata dai test dei sorgenti.

Il file `packaging/migrazione-linux.desktop` è il modello per il menu applicazioni: `Exec` deve raggiungere l'eseguibile installato. Non è prevista un'installazione di sistema automatica durante la build.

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
