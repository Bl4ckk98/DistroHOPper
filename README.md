# Migrazione Linux

Porta app, impostazioni e file da un sistema Linux a un altro. Un'unica applicazione con interfaccia grafica, comandi per il terminale, copie incrementali e report delle operazioni.

La versione 3 sostituisce il vecchio script unico. Il motore è indipendente dalla GUI: copie manuali, pianificate e trasferimenti usano le stesse scelte e verifiche.

## Avvio

Serve Linux con Python 3.11 o successivo. Per installare dai sorgenti:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install '.[gui]'
.venv/bin/migrazione-linux
```

Senza desktop, il comando mostra l'aiuto. `migrazione-linux gui` apre esplicitamente la finestra. Avvia il programma come utente normale: la password amministratore viene chiesta quando una scelta richiede modifiche al sistema.

Puoi anche usare l'eseguibile portatile prodotto da `tools/build-portable.sh`, senza installare Python o PySide6 sul computer di destinazione. Quando esegui una copia locale dal programma portatile, viene conservato anche l'eseguibile nella cartella accanto alla copia, con suffisso `.program`, insieme a restic se disponibile. Gli strumenti di sistema elencati sotto restano necessari per le rispettive funzioni. Consulta la [compatibilità della build](docs/development.md) prima di portare l'ELF su un altro sistema.

## La prima copia

1. Apri **Back up** e scegli un disco, una cartella o un server SSH.
2. Scegli le singole app e cartelle. L'ispettore spiega ogni voce; il totale mostra quanto spazio serve.
3. Se usi restic, scegli la password del repository. Nella copia a specchio puoi cifrare separatamente chiavi e dati di sistema.
4. Controlla il riepilogo. Puoi salvare le scelte come lavoro e ripetere la copia ogni giorno, settimana o mese.
5. Avvia la copia. I passaggi, i messaggi e il registro mostrano cosa accade. Il report rimane in **History** ed è esportabile in HTML o JSON.

Una copia su un altro disco protegge anche dalla formattazione della sorgente. Una cartella sullo stesso disco non offre questa protezione.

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

Per l'individuazione automatica serve UDP 47811; la ricezione usa TCP 47810 oppure la porta libera mostrata nell'interfaccia. Puoi inserire l'indirizzo a mano. Il programma non modifica il firewall. La destinazione predefinita è `~/.local/share/migrazione-linux/received/`.

## Cosa viene portato

Impostazioni della home, dati Flatpak, profili browser e app, shell e dotfile, cartelle personali, salvataggi e librerie Steam, chiavi SSH e GPG, portachiavi, Wi-Fi e VPN, container e volumi, elenchi di pacchetti e strumenti, impostazioni di sistema selezionate. La disponibilità dipende da ciò che è installato e dai permessi concessi.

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
migrazione-linux inventory --fast
migrazione-linux backup --to /percorso/disco --backend mirror --no-secrets
migrazione-linux backup --to ssh://utente@server/srv/copie --backend restic --password-file /percorso/password
migrazione-linux copies /percorso/disco
migrazione-linux preview --from /percorso/disco
migrazione-linux restore --from /percorso/disco
migrazione-linux verify --from /percorso/disco --read-percent 5
migrazione-linux jobs list
migrazione-linux history
migrazione-linux receive
```

Usa `--select SEZIONE/VOCE` e `--exclude SEZIONE/VOCE` per modificare la selezione; gli identificativi sono mostrati da `inventory`. `--no-secrets` esclude le categorie sensibili. Per restic `restore --snapshot-id ID` sceglie uno snapshot dei metadati. I comandi espongono i dettagli con `--help`.

## Guide e verifica

- [Architettura e personalizzazione](docs/architecture.md)
- [Sviluppo, build e controlli](docs/development.md)
- [Lavoro recuperato e limiti di validazione](docs/handoff.md)
- [Risultati delle verifiche](docs/verification.md)
- [Changelog](CHANGELOG.md)

Le copie v2 vengono riconosciute leggendo il manifest come dati, senza eseguirlo. Il ripristino v2 non è implementato dalla v3; il vecchio script in `legacy/` è conservato come riferimento storico e contiene difetti noti. Non usarlo per aprire copie non fidate.

I font Overpass e Overpass Mono sono distribuiti con la loro [licenza SIL Open Font License](src/migrazione/gui/fonts/OFL-Overpass.txt).
