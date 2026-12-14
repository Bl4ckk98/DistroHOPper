# Architettura e personalizzazione

`src/distrohopper/` contiene l'applicazione. `legacy/` conserva lo script iniziale; non partecipa al programma v3.

| Cartella | Responsabilità |
| --- | --- |
| `core` | Modelli, eventi, processi, percorsi XDG, impostazioni, cronologia e traduzioni |
| `engine` | Inventario, backup, ripristino, verifica, blocco delle operazioni e timer |
| `modules` | Categorie di dati e adattamenti tra distribuzioni |
| `storage` | Specchio rsync, repository restic, individuazione delle copie |
| `privileged` | Helper con protocollo JSON e operazioni amministrative definite |
| `snapshot` | Istantanee btrfs della home |
| `transfer` | Trasporto TLS e individuazione nella rete locale |
| `cli`, `gui` | Due interfacce allo stesso motore |
| `knowledge` | Tabelle TOML di pacchetti, profili, strumenti ed esclusioni |

## Stato locale

Il programma rispetta `XDG_CONFIG_HOME`, `XDG_STATE_HOME`, `XDG_DATA_HOME` e `XDG_CACHE_HOME`.

- Configurazione: `~/.config/distrohopper/`, con `settings.toml`, `jobs/` e `knowledge/`.
- Cronologia, registri e file sostituiti: `~/.local/state/distrohopper/`.
- Scelte ricordate: `choices.json` nella cartella di stato, con un piano per «export» (Copia) e uno per «restore» (Ripristina). Si salvano quando si lascia il passo di scelta, in avanti o indietro (`core/choices.py`); al caricamento successivo `Plan.from_inventory` le riapplica, sotto-elementi e alternative compresi. Un lavoro salvato ha la precedenza sulla memoria. «Reimposta le scelte» riporta tutto ai valori consigliati, sotto-elementi compresi, e cancella la memoria di quel tipo.
- Strumenti scaricati e copie ricevute: `~/.local/share/distrohopper/`.
- Metadati estratti e area di lavoro: `~/.cache/distrohopper/`.

La cartella del programma contenente copie ricevute, log e cache viene esclusa dai backup della home. Le scelte salvate vengono portate, ma i timer importati restano spenti dopo un ripristino.

## Tabelle estendibili

Copia i file pertinenti da `src/distrohopper/knowledge/` a `~/.config/distrohopper/knowledge/`, mantenendo il formato TOML. Le tabelle personali vengono lette dopo quelle incluse. I pacchetti descrivono equivalenze tra famiglie di distribuzioni, i profili indicano percorsi nativi, Flatpak e Snap e le esclusioni evitano cache e dati rigenerabili. Nella tabella dei tool, `package` dà il nome del pacchetto comune alle famiglie non elencate e `brew` la formula Homebrew dei tool da terminale. Questa formula viene proposta sui sistemi a immagine e come alternativa al pacchetto quando il vecchio sistema usava Homebrew.

Le traduzioni sono file `.po` in `src/distrohopper/locale/`, letti direttamente. Le stringhe sorgente sono in inglese; il catalogo italiano è completo. Un nuovo catalogo rende la lingua disponibile nelle impostazioni, e il cambio di lingua ricostruisce la finestra senza riavvio. `tools/i18n.py` estrae le stringhe (`extract`), elenca quelle da tradurre (`check it`) e aggiunge le nuove a un catalogo (`update it`); `tests/test_i18n.py` controlla completezza e segnaposto.

## Alternative

Una voce dell'inventario può indicare in `data["alt"]` (`sezione/voce`) un altro modo di ottenere la stessa cosa, per esempio `programs/htop` e `brew/brew:htop`. Delle due se ne sceglie al massimo una: `Plan.settle` risolve i conflitti tenendo la voce consigliata, o quella indicata esplicitamente con `--select`. La selezione grafica toglie la spunta all'alternativa e il pannello laterale offre il passaggio all'altra. `data["via"]` dà un nome breve al modo, come «Homebrew» o «pacchetto di sistema». `data["alt_note"]`, se presente, sostituisce la frase sui due modi di installare.

Una voce che rappresenta un file può indicarne il percorso in `data["path"]` (`model.PATH`), come fanno i file di `/etc` nel ripristino. La selezione grafica mette queste voci in un albero di cartelle, al posto della prima di loro. Ogni cartella ha una casella che accende o spegne tutti i suoi file. Una cartella con un solo file non diventa un nodo, e una catena di cartelle senza file propri occupa una riga sola (`systemd/system/`). Le cartelle esistono solo nella vista: il piano registra soltanto le voci.

Anche i file della shell (`.bashrc`, `config.fish` e simili) usano una coppia di alternative quando la copia viene da un'altra distribuzione e il file è diverso da quello di qui: `shell/merge:<file>` tiene il file di questo sistema e aggiunge le righe dell'utente, `shell/old:<file>` rimette quello vecchio intero. Senza nessuna delle due resta il file di questo sistema. In quel caso le impostazioni delle app non elencano e non copiano quei file (`shell_files_to_merge`), così ogni file si sceglie in un posto solo.

## Il desktop sul nuovo sistema

Le impostazioni del desktop arrivano come file, ma alcune parti dipendono da cosa c'è sul sistema di arrivo. La regola vale per ogni desktop, ciascuno con i suoi file: un'impostazione che nomina un'app, un programma o un'icona assente qui lascia il posto a quella di questo sistema o al predefinito del desktop.

- **Aspetto.** La voce `config/_look` porta tema, colori, icone, puntatore e bordi delle finestre. Senza di essa `modules/look.py` lascia fuori i file che contengono solo l'aspetto (`kdedefaults/`, Kvantum, CSS di GTK). Rimette poi le chiavi d'aspetto che questo sistema aveva: `kdeglobals`, `plasmarc`, `kcminputrc` e `kwinrc` per KDE, `lxqt.conf` e `session.conf` per LXQt, `qt5ct`/`qt6ct`, `settings.ini` di GTK, `~/.icons/default/index.theme` per il puntatore, e le proprietà di `xsettings.xml` e `xfwm4.xml` per Xfce. Le chiavi che qui non c'erano vengono tolte, così vale di nuovo il predefinito. Per GNOME, Cinnamon e MATE la stessa scelta toglie le chiavi del tema da quanto passa a `dconf load`.
- **App predefinite, app fissate, icona del menu.** `modules/fit.py` lo fa per ogni desktop. Terminale, browser, gestore dei file e posta: `kdeglobals` (KDE), `helpers.rc` (Xfce), `session.conf` (LXQt) e i gruppi dconf di GNOME, Cinnamon e MATE. Se il programma nominato non c'è, torna il valore che questo sistema aveva prima del ripristino, oppure la chiave viene tolta. Senza questo, con `TerminalApplication=ptyxis` e Ptyxis assente, ogni app con `Terminal=true` non parte. Le app fissate per ID (preferiti di GNOME e Cinnamon, dock di Budgie, lanciatori di Cinnamon e LXQt) prendono l'ID equivalente o vengono tolte. L'icona del menu di Xfce, Cinnamon, LXQt e Budgie torna quella predefinita se qui non esiste.
- **Variabili.** `EDITOR`, `VISUAL`, `PAGER`, `TERMINAL`, `BROWSER` e simili che nominano un programma assente: da `/etc/environment` non vengono proposte, in `~/.config/environment.d` diventano commenti. Su Bazzite, per esempio, `/etc/environment` contiene `EDITOR=/usr/bin/msedit`.
- **Pannello di Plasma.** Ha un formato suo: `modules/plasma.py` corregge il layout ripristinato prima che Plasma riparta. A quel punto app e Flatpak sono già installate; Plasma, se ripartisse prima, scarterebbe i lanciatori che non trova e salverebbe la lista accorciata. I lanciatori della barra diventano ID delle app (`applications:…`), validi per Flatpak di sistema o dell'utente. Se l'app è qui in un'altra forma, prendono l'ID equivalente, per esempio `steam.desktop` e `com.valvesoftware.Steam.desktop`; un'app che non c'è viene tolta. Un'icona assente qui, come il logo della vecchia distribuzione sul pulsante del menu, viene sostituita da quella che lo stesso applet aveva su questo sistema, oppure viene tolta.
- **Voci del menu.** I controlli finali spostano nei file sostituiti le voci di `~/.local/share/applications`, sottocartelle comprese, e di `~/.config/autostart` che non possono partire. Sono quelle di un comando assente, di una Flatpak non installata, di un container distrobox che non esiste, di un gioco Steam non installato o di Waydroid non inizializzato. Un lanciatore della barra che puntava a una di esse viene tolto con Plasma fermo.
- **Identità del computer.** Identità Tailscale e chiavi del server SSH sono proposte spuntate solo se la copia viene da questo computer: stessa installazione (`machine-id`), stessa scheda di rete con indirizzo di fabbrica o stesso adattatore Bluetooth. Su un altro computer due macchine con la stessa identità Tailscale si rubano la connessione, e con MagicDNS smettono di risolvere i nomi.

## Formati delle copie

Lo specchio contiene `manifest.json`, `lists/`, `data/<categoria>/`, `secure/` e `versions/`. Il manifest è JSON, mai codice da eseguire. Le copie successive usano rsync e conservano i file modificati nelle versioni.

Restic salva uno snapshot per categoria e uno snapshot di metadati per esecuzione. Il manifest dei metadati collega gli snapshot delle categorie. La conservazione si applica alle copie complete e protegge anche gli snapshot più vecchi ancora referenziati, comprese categorie omesse nelle esecuzioni automatiche. Un piccolo file JSON pubblico accanto al repository permette di individuare la copia prima dello sblocco: contiene nome del computer, distribuzione e data, non le credenziali.

Lo specchio verifica la leggibilità dei file; non possiede un catalogo di checksum che dimostri l'uguaglianza con la sorgente. Restic verifica la struttura del repository e può leggere una percentuale dei dati con `verify --read-percent`, fino a 100 per una lettura completa.

## Privilegi

L'applicazione gira come utente normale. Il primo intervento amministrativo avvia un helper attraverso pkexec oppure sudo. L'helper accetta solo nomi di operazioni registrati e argomenti strutturati. Le operazioni su sudoers e fstab comprendono la validazione della configurazione. Il helper termina alla fine dell'esecuzione.

L'anteprima salta le modifiche richieste dal motore, ma deve leggere le copie, estrarre metadati temporanei e scrivere il proprio report locale. Non è una modalità senza scritture sul disco dell'applicazione.
