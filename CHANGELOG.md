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

La versione resta identificata come sviluppo finché non viene validata su migrazioni reali e su più distribuzioni.
