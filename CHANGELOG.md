# Novità

## 3.0.0.dev0 · 12 dicembre 2026

La riscrittura dello script 2.0 è ora un'applicazione Python con interfaccia PySide6 e CLI condivisa.

- Backup incrementali a specchio o con restic: cifratura completa, versioni e destinazioni SSH.
- Trasferimento tra computer con codice monouso e connessione cifrata.
- Scelta di singole app e cartelle, anteprima del ripristino, report e recupero dei file sostituiti.
- Lavori salvati e timer systemd, con password nel portachiavi e gestione delle destinazioni scollegate.
- Moduli e tabelle estendibili per distribuzioni, profili e strumenti; istantanee btrfs opzionali.
- Completamento dell'integrazione GUI, gestione dell'arresto, conservazione coerente degli snapshot restic, build portatile e documentazione.
- Correzioni al motore restic, agli attributi dei file ripristinati e alla gestione degli annullamenti incompleti; un errore di copia di una categoria viene segnalato come errore dell'operazione.

- Interfaccia in italiano: catalogo completo, scelta della lingua nelle impostazioni con effetto immediato, anche per il tema; controllo automatico di traduzioni e segnaposto.
- Menu a tendina che si aprono come elenco scorrevole; la rotellina sopra un menu o un campo numerico non selezionato scorre la pagina invece di cambiarne il valore.
- Impostazioni del desktop e di sistema: ripristino del layout di tastiera del desktop e della schermata di accesso, immagine dell'utente nella schermata di accesso, configurazioni di SDDM, GDM e LightDM modificate dall'utente (riconosciute anche quando appartengono a un pacchetto), avviso quando il nuovo sistema usa un altro desktop. Test di migrazione completa delle impostazioni di KDE Plasma, GNOME (dconf), Xfce e Hyprland.
- Strumento di anteprima: tema applicato prima di creare la finestra (prima mostrava il carattere di ripiego), nessuna lettura dei dischi reali, lingua selezionabile.

- Nuovo nome: DistroHOPper (comando `distrohopper`, cartelle `~/.config/distrohopper` e simili, copie `distrohopper-<computer>`). Le cartelle con il nome precedente vengono spostate al primo avvio, le copie `migrazione-linux-*` vengono ancora trovate e i blocchi della shell scritti dal vecchio script vengono riconosciuti.
- Logo e identità: marchio a cartello con il salto tra due piattaforme, nella barra laterale, come icona della finestra e nel README, con schermate dell'app; voce di menu e icona installabili per l'utente (`distrohopper menu install` o dalle impostazioni).
- Build portatile in un container AlmaLinux 9 con podman, adatta anche ai sistemi immutabili, oppure con il Python del sistema in un ambiente separato per versione; risolve l'errore `No module named PyInstaller` dovuto a un ambiente creato dentro l'editor in Flatpak.

- AppImage: riconosciute dal loro contenuto, elencate nella copia con un avviso per quelle in cartelle escluse; al ripristino viene proposta la libreria FUSE 2 con il nome giusto per ogni distribuzione. Test del client Nextcloud in AppImage spostato da una home in `/var/home` a una in `/home`.
- Build: la prova del pacchetto nel container gira come utente normale; un avvio della GUI non riuscito mostra la causa reale invece di un generico «serve PySide6».

- Eseguibile portatile: i programmi avviati da DistroHOPper non ereditano più le librerie e i plugin Qt inclusi. Prima `findmnt` falliva su Bazzite e l'elenco dei dischi restava vuoto (BigSSD non compariva); lo stesso valeva per rsync, ssh, gpg, openssl e per il riavvio di Plasma. Nuovo `--check-tools`, eseguito dalla prova del pacchetto.
- Cartelle personali ad albero: ogni cartella si apre sulle sottocartelle, a qualsiasi profondità, con le dimensioni calcolate in background; si possono copiare solo alcune parti, i file diretti di una cartella sono una voce a sé e i lavori salvati ricordano la scelta.

La versione resta identificata come sviluppo finché non viene validata su migrazioni reali e su più distribuzioni.
