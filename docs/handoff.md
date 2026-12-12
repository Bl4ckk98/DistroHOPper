# Continuità del lavoro

Ricostruzione del 12 dicembre 2026 dalla cronologia Git e dalla conversazione locale dell'agente precedente.

## Richiesta confermata

Un programma completo per uso personale avanzato, indipendente dal passaggio tra due distribuzioni specifiche, con interfaccia curata e leggibile, restic, trasferimento diretto, destinazioni SSH, istantanee btrfs e documentazione. L'utente aveva escluso la necessità di correggere prima il vecchio script.

La riscrittura serviva anche a eliminare l'esecuzione dei manifest shell non fidati, le copie non incrementali su NTFS/exFAT e i limiti di modularità dello script unico. Python e PySide6 erano stati scelti per condividere motore, CLI e GUI e poter produrre un eseguibile portatile.

## Punto di interruzione

I commit fino ad `a3bcf2f` contenevano nucleo, moduli, CLI e trasferimento. Le sette pagine GUI e i componenti condivisi erano presenti come file non tracciati. L'ultimo messaggio dell'agente indicava il raggiungimento del limite di utilizzo mentre controllava gli screenshot delle pagine finali. Non risultava una consegna completa.

Mancavano documentazione, materiale di distribuzione e test di integrazione della GUI. La suite iniziale conteneva 28 test.

## Completamento

L'interfaccia esistente è stata mantenuta e collegata ai percorsi di esecuzione verificati. Il lavoro aggiunge prove di regressione per l'arresto dei processi, il riuso dei lettori fra anteprima e ripristino, la rimozione delle istantanee dopo interruzione e la conservazione dei dati referenziati dai manifest restic. Comprende inoltre selezione delle versioni, verifica delle copie nella GUI, gestione delle password pianificate senza ripiego silenzioso su file in chiaro, documentazione e build portatile.

## Limiti da conservare nella consegna

- I test automatici operano su dati fittizi; non dimostrano una migrazione reale completa tra tutte le distribuzioni.
- Installazioni di pacchetti, accesso amministrativo, portachiavi, timer, modifiche del desktop e snapshot btrfs vanno verificati in una VM o su un sistema di prova.
- Il trasferimento viene provato sulla rete di loopback; Wi-Fi, firewall e due computer fisici richiedono una prova dedicata.
- L'interfaccia è in italiano e in inglese; altre lingue richiedono un catalogo `.po`.
- La v3 individua le copie v2, ma non le ripristina. Lo script storico conserva difetti noti.
- La verifica dello specchio controlla la leggibilità; la verifica crittografica dei contenuti è fornita da restic.
- L'annullamento rimette i file della home sostituiti; non è un rollback completo del sistema.

I risultati numerici delle verifiche effettivamente eseguite sono riportati nella consegna della sessione; non confondere queste limitazioni con prove riuscite.
