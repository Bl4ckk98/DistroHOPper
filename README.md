<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/distrohopper-wordmark-dark.svg">
    <img src="docs/assets/distrohopper-wordmark.svg" alt="DistroHOPper" width="440">
  </picture>
</p>

<p align="center"><strong>Cambia distribuzione Linux senza ricominciare da zero.</strong></p>

DistroHOPper salva app, impostazioni, chiavi e file del tuo sistema e li riporta su un'altra distribuzione o su un altro computer: traduce i nomi dei pacchetti, sposta i profili tra versioni Flatpak, Snap e native, unisce i file della shell e ti dice cosa resta da fare a mano. Copie su disco, su un server SSH o direttamente da un computer all'altro, con anteprima prima di ogni ripristino.

<p align="center"><img src="docs/assets/screenshot-overview.png" alt="La panoramica di DistroHOPper: ultima copia, copie pianificate e dati del computer" width="820"></p>

È la versione 3 del programma nato come Migrazione Linux: un motore unico per interfaccia grafica, terminale e copie pianificate.

## Avvio

Il modo più semplice è l'eseguibile portatile: un solo file, con Python e Qt inclusi, che funziona anche sui sistemi immutabili. Vedi [Costruire l'eseguibile](#costruire-leseguibile).

Dai sorgenti serve Python 3.11 o successivo:

```sh
python3 -m venv --clear .venv
.venv/bin/python -m pip install '.[gui]'
.venv/bin/distrohopper
```

Crea l'ambiente con il Python del sistema su cui lo userai. Un `.venv` creato dentro un editor in Flatpak (per esempio VS Code da Flathub) usa un altro Python e dal terminale dell'host non trova i suoi pacchetti: è l'errore `No module named PyInstaller`. In quel caso ricrealo con `--clear` da un terminale dell'host.

Per aggiungere il programma al menu delle applicazioni: `distrohopper menu install`, oppure **Impostazioni → Menu delle applicazioni**.

Senza desktop, il comando mostra l'aiuto. `distrohopper gui` apre esplicitamente la finestra. Avvia il programma come utente normale: la password amministratore viene chiesta quando una scelta richiede modifiche al sistema.

Puoi anche usare l'eseguibile portatile prodotto da `tools/build-portable.sh`, senza installare Python o PySide6 sul computer di destinazione. Quando esegui una copia locale dal programma portatile, viene conservato anche l'eseguibile nella cartella accanto alla copia, con suffisso `.program`, insieme a restic se disponibile. Gli strumenti di sistema elencati sotto restano necessari per le rispettive funzioni. Consulta la [compatibilità della build](docs/development.md) prima di portare l'ELF su un altro sistema.

## La prima copia

1. Apri **Back up** e scegli un disco, una cartella o un server SSH.
2. Scegli le singole app e cartelle; apri una cartella personale per prenderne solo alcune sottocartelle, a qualsiasi profondità. L'ispettore spiega ogni voce; il totale mostra quanto spazio serve.
3. Se usi restic, scegli la password del repository. Nella copia a specchio puoi cifrare separatamente chiavi e dati di sistema.
4. Controlla il riepilogo. Puoi salvare le scelte come lavoro e ripetere la copia ogni giorno, settimana o mese.
5. Avvia la copia. I passaggi, i messaggi e il registro mostrano cosa accade. Il report rimane in **History** ed è esportabile in HTML o JSON.

Una copia su un altro disco protegge anche dalla formattazione della sorgente. Una cartella sullo stesso disco non offre questa protezione.

## Costruire l'eseguibile

Su qualsiasi distribuzione, anche immutabile (Bazzite, Silverblue, Kinoite, Aurora, Bluefin), con podman o docker:

```sh
tools/build-portable.sh
./dist/distrohopper
```

La build gira in un container AlmaLinux 9 e non installa nulla nel sistema: la prima volta scarica circa 400 MB, che restano in `~/.cache/distrohopper-build` per le build successive. Il file `dist/distrohopper` funziona sulle distribuzioni con glibc 2.34 o successiva: Ubuntu 22.04 e seguenti, Debian 12, Fedora, RHEL 9, Arch, CachyOS, openSUSE Tumbleweed. Non su Debian 11 né su openSUSE Leap 15.

Per includere restic nell'eseguibile: `DISTROHOPPER_RESTIC=/percorso/restic tools/build-portable.sh`.

Senza container, con il Python del sistema:

```sh
tools/build-portable.sh --native
```

È più veloce, ma l'eseguibile richiede una glibc almeno pari a quella del sistema su cui lo costruisci. Altre modalità e controlli sono nella [guida di sviluppo](docs/development.md).

<p align="center"><img src="docs/assets/screenshot-content.png" alt="La scelta del contenuto da copiare, con dimensioni e spiegazione di ogni voce" width="820"></p>

## Quale formato scegliere

| Formato | Quando usarlo | Protezione e versioni |
| --- | --- | --- |
| Specchio, con rsync | File system Linux e cartelle da sfogliare | Dati ordinari in chiaro; file modificati o cancellati conservati per le ultime 3 esecuzioni che li hanno cambiati |
| Repository restic | NTFS, exFAT, SSH, oppure cifratura completa | Tutto cifrato, deduplicato e incrementale; scelta delle versioni da ripristinare |
| Trasferimento diretto | Due computer sulla stessa rete | Connessione TLS con codice monouso; la copia ricevuta è uno specchio locale, in chiaro |

**Automatico** sceglie lo specchio sui file system Linux e restic sugli altri. Su SSH preferisce restic, se disponibile. FAT32 non è supportato.

La password restic non è recuperabile dal programma. La pianificazione dei repository cifrati richiede di salvarla nel portachiavi della sessione. La GUI non ripiega su un file di password in chiaro. Senza portachiavi puoi fare copie manuali; l'API interna permette un file privato solo con consenso esplicito del chiamante.

## Ripristino

Sul nuovo sistema apri **Restore**, scegli la copia e, se necessario, sbloccala. Per restic puoi scegliere la versione. Il programma confronta la copia con il sistema attuale e propone programmi, profili e impostazioni compatibili.

**Preview** mostra le operazioni senza applicarle. Chiudi browser e programmi prima del ripristino effettivo. I file della home sostituiti restano nella cronologia e possono essere rimessi al loro posto con **Undo this restore**. L'annullamento riguarda i file sostituiti della home: non disinstalla pacchetti, non ripristina impostazioni amministrative e non rimuove i file creati dal ripristino.

Dopo un ripristino le pianificazioni importate vengono disattivate. Riattivale quando hai verificato il nuovo sistema.

## Trasferimento in rete

Sul computer nuovo scegli **Transfer → Receive here**. Su quello vecchio scegli **Send this computer**, seleziona il destinatario e inserisci il codice mostrato. Poi scegli il contenuto da inviare. Il destinatario conserva una copia locale che puoi ripristinare anche in seguito.

Per l'individuazione automatica serve UDP 47811; la ricezione usa TCP 47810 oppure la porta libera mostrata nell'interfaccia. Puoi inserire l'indirizzo a mano. Il programma non modifica il firewall. La destinazione predefinita è `~/.local/share/distrohopper/received/`.

## Cosa viene portato

Impostazioni della home, dati Flatpak, profili browser e app, shell e dotfile, cartelle personali, salvataggi e librerie Steam, chiavi SSH e GPG, portachiavi, Wi-Fi e VPN, container e volumi, elenchi di pacchetti e strumenti, impostazioni di sistema selezionate. La disponibilità dipende da ciò che è installato e dai permessi concessi.

**AppImage.** Tornano con la cartella che le contiene (per esempio `~/Applications`, `~/AppImages` o `~/.local/bin`), le loro impostazioni con quelle delle app e le voci di menu e di avvio automatico con `~/.local/share` e `~/.config`, con i percorsi aggiornati se la home cambia posizione. La copia avvisa se un'AppImage sta in una cartella esclusa. Al ripristino viene proposta la libreria FUSE 2, che quasi tutte le AppImage richiedono e che alcune distribuzioni non installano di serie (su Arch e CachyOS è `fuse2`).

Un client come Nextcloud torna collegato: account e cartelle sincronizzate stanno in `~/.config/Nextcloud`, il token di accesso nel portafoglio di KDE o nel portachiavi di GNOME, lo stato della sincronizzazione nella cartella stessa. Per ritrovarlo così com'è servono tre voci: le impostazioni, chiavi e password (con la stessa password di accesso, il portafoglio si sblocca da solo) e la cartella sincronizzata. Senza quest'ultima il client la riscarica dal server; senza il portafoglio chiede di accedere di nuovo.

Le tabelle dei pacchetti distinguono Fedora, Arch, Debian e openSUSE; rilevano anche i sistemi Fedora a immagine.

Le impostazioni del desktop viaggiano con la sezione delle impostazioni: KDE Plasma (`~/.config`, `~/.local/share/plasma`, `~/.local/state`), GNOME, Cinnamon e MATE (dconf, ricaricato al ripristino), Xfce, LXQt, Hyprland e Sway (le loro cartelle in `~/.config`), temi, icone e caratteri dell'utente. Fra le impostazioni di sistema il ripristino propone anche il layout di tastiera del desktop e della schermata di accesso, l'immagine dell'utente nella schermata di accesso e le configurazioni di SDDM, GDM e LightDM modificate da te (queste ultime non selezionate, perché temi e opzioni cambiano tra distribuzioni). Se il nuovo sistema usa un altro desktop, il ripristino lo segnala: le impostazioni vengono portate, ma valgono dopo aver installato quel desktop. I nomi dei pacchetti e i profili noti vengono tradotti usando [tabelle estendibili](docs/architecture.md). Questo non rende intercambiabili tutti i driver o tutti i formati di configurazione: le operazioni da completare a mano sono indicate nel report.

Su btrfs puoi congelare la home con un'istantanea in sola lettura. Su altri file system chiudi le app che scrivono dati durante il backup. Un'istantanea non include il contenuto dei sottovolumi annidati.

## Requisiti delle funzioni

| Strumento | Funzione |
| --- | --- |
| rsync | Scrittura dello specchio; richiesto anche sul server per uno specchio SSH |
| restic ≥ 0.16 | Repository cifrati; scaricabile dalle impostazioni con verifica SHA256 |
| openssh-client | Destinazioni SSH, autenticate con chiave e host già verificato |
| openssl | Certificato temporaneo del trasferimento diretto |
| gpg | Cifratura separata dei dati sensibili nello specchio |
| btrfs-progs | Istantanee btrfs |
| polkit / pkexec o sudo | Operazioni amministrative selezionate |
| secret-tool e portachiavi Secret Service | Password per i lavori pianificati cifrati |
| systemd utente | Pianificazione; le altre funzioni non richiedono i timer |

Flatpak, podman, Docker, Homebrew e gli altri gestori sono necessari solo per le rispettive categorie.

L'interfaccia è in italiano e in inglese e segue la lingua del sistema. Puoi sceglierla in **Settings** (in italiano **Impostazioni**) → **Language**; lingua e tema cambiano subito, senza riavviare. Se è in corso un'operazione, il cambio avviene quando finisce.

## Terminale

```sh
distrohopper inventory --fast
distrohopper backup --to /percorso/disco --backend mirror --no-secrets
distrohopper backup --to ssh://utente@server/srv/copie --backend restic --password-file /percorso/password
distrohopper copies /percorso/disco
distrohopper preview --from /percorso/disco
distrohopper restore --from /percorso/disco
distrohopper verify --from /percorso/disco --read-percent 5
distrohopper jobs list
distrohopper history
distrohopper receive
```

Usa `--select SEZIONE/VOCE` e `--exclude SEZIONE/VOCE` per modificare la selezione; gli identificativi sono mostrati da `inventory`. `--no-secrets` esclude le categorie sensibili. Per restic `restore --snapshot-id ID` sceglie uno snapshot dei metadati. I comandi espongono i dettagli con `--help`.

## Guide e verifica

- [Architettura e personalizzazione](docs/architecture.md)
- [Sviluppo, build e controlli](docs/development.md)
- [Lavoro recuperato e limiti di validazione](docs/handoff.md)
- [Risultati delle verifiche](docs/verification.md)
- [Changelog](CHANGELOG.md)

Le copie v2 vengono riconosciute leggendo il manifest come dati, senza eseguirlo. Il ripristino v2 non è implementato dalla v3; il vecchio script in `legacy/` è conservato come riferimento storico e contiene difetti noti. Non usarlo per aprire copie non fidate.

I font Overpass e Overpass Mono sono distribuiti con la loro [licenza SIL Open Font License](src/distrohopper/gui/fonts/OFL-Overpass.txt).
