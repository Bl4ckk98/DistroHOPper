#!/usr/bin/env bash
#
# Migrazione Linux
#
# Salva app, impostazioni e dati di questo sistema e li ripristina su
# un'altra distribuzione Linux o su un altro computer: Fedora (anche le
# versioni atomiche come Bazzite), Arch e derivate (CachyOS...), Debian,
# Ubuntu, openSUSE. Funziona con KDE, GNOME e gli altri desktop.
#
# Uso:
#   migrazione-linux.sh                 apre il programma
#   migrazione-linux.sh esporta         salva o aggiorna la copia
#   migrazione-linux.sh ripristina      ripristina una copia su questo sistema
#   migrazione-linux.sh anteprima       mostra cosa farebbe il ripristino
#   migrazione-linux.sh pianifica       copia automatica periodica
#   migrazione-linux.sh installa        aggiunge il programma al menu
#
# Opzioni:
#   --dest DIR      dove salvare la copia
#   --da DIR        copia da ripristinare
#   --piano FILE    esegue le scelte scritte in FILE
#   --si            accetta le scelte predefinite senza chiedere
#   --auto          copia pianificata, senza finestre
#   --semplice      usa le finestre semplici (kdialog, zenity o terminale)
#
# Variabili: MIGR_UI=tty|kdialog|zenity, MIGR_MODO=archivio,
#            MIGR_PASSWORD (password della cifratura, per gli script).
#
# L'interfaccia completa usa PySide6: al primo avvio il programma propone di
# scaricarlo (circa 80 MB) in ~/.local/share/migrazione-linux e lo salva anche
# nella copia, così il ripristino funziona senza rete.

set -o pipefail
shopt -s nullglob

VERSIONE=2.0
VERSIONE_FORMATO=2
TITOLO="Migrazione Linux"
SCRIPT=$(readlink -f "${BASH_SOURCE[0]}")
SCRIPT_DIR=${SCRIPT%/*}
ORA=$(date +%Y%m%d-%H%M%S)
UTENTE=${USER:-$(id -un)}
HOST=$(uname -n)
HOST=${HOST%%.*}
CONF_DIR=${XDG_CONFIG_HOME:-$HOME/.config}/migrazione-linux
STATE_DIR=${XDG_STATE_HOME:-$HOME/.local/state}/migrazione-linux
DATA_DIR=${XDG_DATA_HOME:-$HOME/.local/share}/migrazione-linux
SCELTE=$CONF_DIR/scelte.tsv
PRECEDENTI=$HOME/.migrazione-precedenti/$ORA
BREW_PREFIX=/home/linuxbrew/.linuxbrew
SOGLIA_GRANDE=$((256 * 1024 * 1024))
PROTOCOLLO=${MIGR_PROTOCOLLO:-0}

if [[ -x $BREW_PREFIX/bin/brew && ":$PATH:" != *":$BREW_PREFIX/bin:"* ]]; then
	PATH=$PATH:$BREW_PREFIX/bin
fi
export PATH

AZIONE=menu SIMULA=0 AUTO=0 SI=0 SEMPLICE=0 ARG_DEST="" ARG_DA="" ARG_PIANO=""
LOG=/dev/null TMPD="" GNUPG_TMP="" PASSWORD="" UI=tty BK="" MODO="" CROSS=0
PLASMA_FERMATO=0 RIAVVIO_CONSIGLIATO=0 DEST_ESCLUSIONE="" NUM_PASSO=0 ROOT_N=0
R_OK=() R_AVVISI=() R_MANUALE=() PREFISSO_ROOT=() VECCHI_PREFISSI=() STAGING=()
RADICI=() ESC="" ROOT_CMDS=() ROOT_DESC=() ROOT_ESITO=()
P_AZIONE="" P_DEST="" P_DA="" P_SEGRETI="" P_ANTEPRIMA=0
declare -A P_CAT=() P_VOCE=() P_ESCL=()

# ------------------------------------------------------------- categorie

declare -A CAT_NOME=(
	[config]="Impostazioni del desktop e dei programmi"
	[flatpak]="Dati delle app Flatpak (browser compresi)"
	[segreti]="Chiavi, portachiavi e password salvate"
	[rete]="Rete, Bluetooth, stampanti e identità del computer"
	[giochi]="Giochi: salvataggi, Steam, Lutris, Wine"
	[steamgiochi]="Giochi Steam installati"
	[cartelle]="Cartelle personali"
	[container]="Container e volumi"
	[programmi]="Programmi di sistema"
	[flatpakapp]="App Flatpak da installare"
	[shell]="Terminale e shell"
	[brew]="Homebrew"
	[strumenti]="Strumenti per sviluppatori"
	[distrobox]="Container distrobox e volumi"
	[profili]="Profili tra versioni Flatpak, Snap e native"
	[sistema]="Impostazioni di sistema"
	[controlli]="Controlli finali"
)
declare -A CAT_DESC=(
	[config]="File di configurazione in ~/.config, ~/.local e nei file nascosti della home. Le cache non vengono copiate."
	[flatpak]="Contenuto di ~/.var/app: per i browser vuol dire schede, sessioni, estensioni e accessi. La cache non viene copiata."
	[segreti]="Chiavi SSH e GPG, portafoglio di KDE o portachiavi di GNOME, credenziali di Git e GitHub. Si possono cifrare con una password."
	[rete]="Connessioni Wi-Fi e VPN, dispositivi Bluetooth associati, identità SSH e Tailscale del computer, stampanti. Serve la password di amministratore."
	[giochi]="Impostazioni e salvataggi di Steam (compresi i prefix di Proton), Lutris, Wine e umu. I giochi installati sono una voce a parte."
	[steamgiochi]="I giochi Steam installati nella home: molto pesanti, ma evitano di riscaricarli."
	[cartelle]="Le cartelle visibili della home, una per una, e i file sciolti."
	[container]="Immagini complete dei container distrobox (con i programmi installati dentro) e volumi di podman con i loro dati."
	[programmi]="Programmi che avevi installato sul vecchio sistema e che sono disponibili qui, con i nomi tradotti per questa distribuzione."
	[flatpakapp]="App Flatpak ed estensioni (temi, plugin) presenti sul vecchio sistema e non ancora installate qui."
	[shell]="File .bashrc e simili, alias e strumenti del terminale. Unendo i file tieni le impostazioni predefinite di questa distribuzione e aggiungi le tue."
	[brew]="Pacchetti installati con Homebrew. Se Homebrew manca viene installato nella posizione standard."
	[strumenti]="Strumenti installati con pipx o uv: vengono reinstallati con il Python di questo sistema."
	[distrobox]="Container distrobox da ricreare e volumi di podman da reimportare."
	[profili]="Se qui usi un'altra versione di un'app (per esempio Firefox nativo invece che Flatpak o Snap), il profilo viene spostato dove la nuova versione lo cerca."
	[sistema]="Dischi dati, gruppi, shell di accesso, servizi, file personalizzati in /etc, nome del computer, fuso orario e lingua."
	[controlli]="Sistemazione delle voci di avvio e del menu, recupero degli sfondi, controllo di temi e caratteri mancanti."
)
ORDINE_ESPORTA=(config flatpak segreti rete giochi steamgiochi cartelle container)
ORDINE_RIPRISTINO=(programmi flatpakapp config shell flatpak segreti rete giochi steamgiochi cartelle brew strumenti distrobox profili sistema controlli)

# Strumenti da cercare sul vecchio sistema e pacchetto che li fornisce:
# comando  fedora  arch  debian  opensuse   ("aur:" = solo AUR)
TABELLA_STRUMENTI='
flatpak flatpak flatpak flatpak flatpak
rsync rsync rsync rsync rsync
gpg gnupg2 gnupg gnupg gpg2
zstd zstd zstd zstd zstd
git git git git git
curl curl curl curl curl
distrobox distrobox distrobox distrobox distrobox
podman podman podman podman podman
docker moby-engine docker docker.io docker
steam steam steam steam-installer steam
lutris lutris lutris lutris lutris
gamescope gamescope gamescope gamescope gamescope
mangohud mangohud mangohud mangohud mangohud
gamemoded gamemode gamemode gamemode gamemoded
wine wine wine wine wine
winetricks winetricks winetricks winetricks winetricks
kdeconnect-cli kde-connect kdeconnect kdeconnect kdeconnect-kde
kdialog kdialog kdialog kdialog kdialog
zenity zenity zenity zenity zenity
openrgb openrgb openrgb openrgb OpenRGB
tailscale tailscale tailscale tailscale tailscale
syncthing syncthing syncthing syncthing syncthing
btop btop btop btop btop
nvtop nvtop nvtop nvtop nvtop
fish fish fish fish fish
zsh zsh zsh zsh zsh
virsh libvirt libvirt libvirt-clients libvirt
qemu-system-x86_64 qemu-kvm qemu-full qemu-system-x86 qemu-x86
ntfs-3g ntfs-3g ntfs-3g ntfs-3g ntfs-3g
crontab cronie cronie cron cronie
pipx pipx python-pipx pipx python3-pipx
fastfetch fastfetch fastfetch fastfetch fastfetch
input-remapper-control input-remapper aur:input-remapper-git input-remapper input-remapper
waydroid waydroid waydroid waydroid waydroid
'

# Pacchetti con nomi diversi tra le famiglie: fedora  arch  debian  opensuse
TABELLA_PACCHETTI='
golang go golang-go go
golang-go go golang-go go
nc openbsd-netcat netcat-openbsd netcat-openbsd
nmap-ncat nmap ncat ncat
python3 python python3 python3
python3-pip python-pip python3-pip python3-pip
gcc-c++ gcc g++ gcc-c++
vim-enhanced vim vim vim
fd-find fd fd-find fd
kde-connect kdeconnect kdeconnect kdeconnect-kde
android-tools android-tools adb android-tools
openssh-server openssh openssh-server openssh-server
bind-utils bind dnsutils bind-utils
iproute iproute2 iproute2 iproute2
procps-ng procps-ng procps procps
java-21-openjdk jdk21-openjdk openjdk-21-jdk java-21-openjdk
moby-engine docker docker.io docker
p7zip 7zip p7zip-full p7zip
p7zip-plugins 7zip p7zip-full p7zip
gnupg2 gnupg gnupg gpg2
pipx python-pipx pipx python3-pipx
NetworkManager-openvpn networkmanager-openvpn network-manager-openvpn NetworkManager-openvpn
NetworkManager-openconnect networkmanager-openconnect network-manager-openconnect NetworkManager-openconnect
NetworkManager-l2tp networkmanager-l2tp network-manager-l2tp NetworkManager-l2tp
NetworkManager-vpnc networkmanager-vpnc network-manager-vpnc NetworkManager-vpnc
NetworkManager-pptp networkmanager-pptp network-manager-pptp NetworkManager-pptp
NetworkManager-strongswan networkmanager-strongswan network-manager-strongswan NetworkManager-strongswan
NetworkManager-fortisslvpn networkmanager-fortisslvpn network-manager-fortisslvpn NetworkManager-fortisslvpn
NetworkManager-sstp networkmanager-sstp network-manager-sstp NetworkManager-sstp
'

# Profili delle app che esistono in più versioni:
# nome|comandi nativi|id Flatpak|percorso nativo|percorso Flatpak|percorso Snap
TABELLA_PROFILI='Firefox|firefox|org.mozilla.firefox|.mozilla/firefox|.var/app/org.mozilla.firefox/.mozilla/firefox|snap/firefox/common/.mozilla/firefox
Thunderbird|thunderbird|org.mozilla.Thunderbird|.thunderbird|.var/app/org.mozilla.Thunderbird/.thunderbird|snap/thunderbird/common/.thunderbird
LibreWolf|librewolf|io.gitlab.librewolf-community|.librewolf|.var/app/io.gitlab.librewolf-community/.librewolf|-
Google Chrome|google-chrome-stable google-chrome|com.google.Chrome|.config/google-chrome|.var/app/com.google.Chrome/config/google-chrome|-
Chromium|chromium chromium-browser|org.chromium.Chromium|.config/chromium|.var/app/org.chromium.Chromium/config/chromium|snap/chromium/common/chromium
Brave|brave brave-browser|com.brave.Browser|.config/BraveSoftware|.var/app/com.brave.Browser/config/BraveSoftware|snap/brave/current/.config/BraveSoftware
Vivaldi|vivaldi vivaldi-stable|com.vivaldi.Vivaldi|.config/vivaldi|.var/app/com.vivaldi.Vivaldi/config/vivaldi|-
Microsoft Edge|microsoft-edge-stable microsoft-edge|com.microsoft.Edge|.config/microsoft-edge|.var/app/com.microsoft.Edge/config/microsoft-edge|-
Visual Studio Code|code|com.visualstudio.code|.config/Code|.var/app/com.visualstudio.code/config/Code|-
Discord|discord|com.discordapp.Discord|.config/discord|.var/app/com.discordapp.Discord/config/discord|snap/discord/current/.config/discord
Telegram|telegram-desktop Telegram|org.telegram.desktop|.local/share/TelegramDesktop|.var/app/org.telegram.desktop/data/TelegramDesktop|snap/telegram-desktop/current/.local/share/TelegramDesktop
OBS Studio|obs|com.obsproject.Studio|.config/obs-studio|.var/app/com.obsproject.Studio/config/obs-studio|snap/obs-studio/current/.config/obs-studio
Steam|steam|com.valvesoftware.Steam|.local/share/Steam|.var/app/com.valvesoftware.Steam/.local/share/Steam|-'

# ------------------------------------------------------------- esclusioni
# Schemi rsync: con "/" iniziale valgono dalla radice della home, gli altri
# per qualunque cartella con quel nome.

ESCLUSI_CACHE='.cache/
Cache/
cache/
Caches/
CacheStorage/
Code Cache/
GPUCache/
GrShaderCache/
GraphiteDawnCache/
DawnCache/
DawnGraphiteCache/
DawnWebGPUCache/
ShaderCache/
ScriptCache/
CachedData/
CachedExtensionVSIXs/
component_crx_cache/
Crash Reports/
Crashpad/
Singleton*
.parentlock
firefox/*/lock
thunderbird/*/lock
.thunderbird/*/lock
.librewolf/*/lock
__pycache__/
.Trash-*/'
DU_ESCLUSI=(--exclude=Cache --exclude=cache --exclude=Caches --exclude=CacheStorage
	"--exclude=Code Cache" --exclude=GPUCache --exclude=GrShaderCache --exclude=ShaderCache
	--exclude=CachedData --exclude=__pycache__ "--exclude=Crash Reports" --exclude=Crashpad)

TOP_ESCLUSI=" .cache .var .steam .steampath .steampid .nv .wine .dbus .gvfs
 .Xauthority .ICEauthority .ssh .gnupg .git-credentials .netrc .pgpass .aws .kube
 .docker .password-store .migrazione-precedenti "

ESCLUSI_CONFIG='/.local/share/Steam/
/.local/share/containers/
/.local/share/flatpak/
/.local/share/Trash/
/.local/share/baloo/
/.local/share/lutris/
/.local/share/wineprefixes/
/.local/share/umu/
/.local/share/waydroid/
/.local/share/kwalletd/
/.local/share/keyrings/
/.local/share/migrazione-linux/
/.local/state/migrazione-linux/
/.config/gh/
/.npm/_cacache/
/.cargo/registry/
/.cargo/git/
/.rustup/downloads/
/.rustup/tmp/
/.gradle/caches/
/.m2/repository/
/.bun/install/cache/'

SEGRETI_RADICI=(.ssh .gnupg .git-credentials .netrc .pgpass .aws .kube .docker
	.password-store .local/share/kwalletd .local/share/keyrings .config/gh)
declare -A SEGRETI_NOME=([.ssh]="Chiavi SSH" [.gnupg]="Chiavi GPG" [.git-credentials]="Credenziali di Git"
	[.netrc]="Credenziali .netrc" [.pgpass]="Password di PostgreSQL" [.aws]="Credenziali AWS"
	[.kube]="Configurazione Kubernetes" [.docker]="Credenziali Docker" [.password-store]="Archivio di pass"
	[.local/share/kwalletd]="Portafoglio di KDE (password di browser, Wi-Fi e app)"
	[.local/share/keyrings]="Portachiavi di GNOME" [.config/gh]="Accesso a GitHub CLI")
ESCLUSI_SEGRETI='/.gnupg/S.*
*.lock'

ESCLUSI_STEAM='steamapps/common/
steamapps/shadercache/
steamapps/downloading/
steamapps/temp/
steamapps/workshop/
steamapps/appmanifest_*.acf
appcache/httpcache/
depotcache/'
ESCLUSI_STEAMGIOCHI='steamapps/shadercache/
steamapps/downloading/
steamapps/temp/
steamapps/compatdata/
steamapps/libraryfolders.vdf'

DIR_ETC_PERSONALI=(/etc/udev/rules.d /etc/sysctl.d /etc/modprobe.d /etc/modules-load.d
	/etc/X11/xorg.conf.d /etc/systemd/system /etc/systemd/user /etc/systemd/logind.conf.d
	/etc/systemd/journald.conf.d /etc/systemd/resolved.conf.d /etc/systemd/sleep.conf.d
	/etc/systemd/system.conf.d /etc/systemd/user.conf.d /etc/security/limits.d
	/etc/NetworkManager/conf.d /etc/NetworkManager/dispatcher.d /etc/tmpfiles.d
	/etc/containers/systemd /etc/cron.d /etc/profile.d /etc/environment.d /etc/sudoers.d
	/etc/polkit-1/rules.d /etc/dracut.conf.d /etc/fonts/conf.d /etc/xdg/autostart)

# Servizi di sistema che non si riattivano da soli: componenti di base,
# alternative in conflitto tra distribuzioni, servizi della distribuzione.
SERVIZI_ESCLUSI='^(systemd-|getty@|serial-getty|autovt|container-getty|dbus|NetworkManager|ModemManager|wpa_supplicant|iwd|connman|sddm|gdm|lightdm|plasmalogin|greetd|ly|lxdm|display-manager|firewalld|ufw|nftables|iptables|ip6tables|tuned|tlp|power-profiles-daemon|auditd|audit-|chronyd|ntpd|rpm-ostree|ostree|bootc|bootloader|flatpak|fwupd|dnf|pacman|apt|unattended|zram|lvm|dm-event|mdmonitor|multipathd|nvidia|akmods|dkms|selinux|apparmor|avahi|bluetooth|upower|udisks2|accounts-daemon|polkit|rtkit|switcheroo|thermald|irqbalance|smartd|fstrim|btrfs|snapper|reflector|paccache|grub|sshd-keygen|remote-fs|rpcbind|nfs-|uresourced|ublue|bazzite|cachyos|fedora|greenboot|rpmdb|authselect|fips|mcelog|lm_sensors|qemu-guest|vbox|vmtoolsd|vgauthd|spice|kmsconvt|dmemcg|ds-inhibit|incus-workaround|intel_lpmd|sssd|pcscd|cups-browsed|logrotate|raid-check|unbound|uupd|man-db|plocate|updatedb|shadow|archlinux-keyring|cronie|crond|cron|atd|import-state|ldconfig|kmod|sysstat|abrt|mlocate|dracut|initrd|plymouth|rngd|haveged|wireplumber|pipewire|ananicy|scx|chwd|limine|snapd|apport|whoopsie|kerneloops|packagekit|plasma-|kde|gnome-|gvfs|geoclue|colord|realmd|cockpit-wsinstance|cups-pk-helper)'

# ------------------------------------------------------------- utilità

log() { printf '%s\n' "$*" | tee -a "$LOG" >&2; }

# Righe per l'interfaccia completa: iniziano con @@ e stanno su una riga.
proto() {
	((PROTOCOLLO)) || return 0
	local m=$*
	m=${m//$'\n'/\\n}
	printf '@@%s\n' "$m"
}

titolo() {
	((NUM_PASSO++))
	log ""
	log "==> $*"
	proto "PASSO $NUM_PASSO $*"
}
fatto() {
	R_OK+=("$*")
	if ((SIMULA)); then log "  previsto: $*"; else log "  fatto: $*"; fi
	proto "OK $*"
}
avviso() {
	R_AVVISI+=("$*")
	log "  attenzione: $*"
	proto "AVVISO $*"
}
manuale() {
	R_MANUALE+=("$*")
	log "  da fare a mano: $*"
	proto "MANUALE $*"
}
nome_breve() { printf '%s' "${CAT_NOME[$1]}"; }

in_lista() {
	local x=$1 y
	shift
	for y; do [[ $x == "$y" ]] && return 0; done
	return 1
}
in_righe() { [[ -n $2 ]] && grep -qxF -- "$1" <<<"$2"; }

umano() {
	numfmt --to=iec --suffix=B --format='%.1f' -- "${1:-0}" 2>/dev/null || printf '%s byte' "${1:-0}"
}

dimensione() {
	(($#)) || { echo 0; return; }
	du -sb "${DU_ESCLUSI[@]}" -- "$@" 2>/dev/null | awk '{ s += $1 } END { print s + 0 }'
}

notifica() {
	command -v notify-send >/dev/null && notify-send -a "$TITOLO" -i drive-harddisk "$1" "${2:-}" 2>/dev/null
	return 0
}

sed_re() { printf '%s' "$1" | sed 's/[][\.*^$|]/\\&/g'; }
sed_sost() { printf '%s' "$1" | sed 's/[\&|]/\\&/g'; }
q() { printf '%q' "$1"; }

# Riga di inventario: campi separati da tabulazioni, senza a capo interni.
# I campi vuoti diventano "-": read con IFS=tab fonderebbe le tabulazioni.
rec() {
	local out="" f primo=1
	for f; do
		f=${f//$'\t'/ }
		f=${f//$'\n'/ }
		[[ -n $f ]] || f=-
		if ((primo)); then out=$f; primo=0; else out+=$'\t'$f; fi
	done
	printf '%s\n' "$out"
}

run() {
	if ((SIMULA)); then
		log "  [anteprima] $(printf '%q ' "$@")"
		return 0
	fi
	log "  \$ $(printf '%q ' "$@")"
	"$@" 2>&1 | tee -a "$LOG"
	return "${PIPESTATUS[0]}"
}

prepara_root() {
	if ((EUID == 0)); then
		PREFISSO_ROOT=()
	elif ((AUTO)); then
		PREFISSO_ROOT=(sudo -n)
	elif [[ -t 0 ]] && command -v sudo >/dev/null; then
		PREFISSO_ROOT=(sudo)
	elif command -v pkexec >/dev/null; then
		PREFISSO_ROOT=(pkexec)
	else
		PREFISSO_ROOT=(false)
	fi
}

# I comandi da amministratore si accodano e partono tutti insieme, così la
# password viene chiesta una volta sola per blocco.
root_accoda() {
	local d=$1
	shift
	ROOT_DESC+=("$d")
	ROOT_CMDS+=("$(printf '%q ' "$@")")
}
root_accoda_sh() {
	ROOT_DESC+=("$1")
	ROOT_CMDS+=("$2")
}

root_esegui() {
	local f i riga n=${#ROOT_CMDS[@]} eseguiti=0
	((n)) || return 0
	((ROOT_N++))
	f=$TMPD/amministratore-$ROOT_N.sh
	{
		printf '#!/bin/bash\n# Migrazione Linux: %s\n' "$1"
		for i in "${!ROOT_CMDS[@]}"; do
			printf '\n# %s\n' "${ROOT_DESC[i]}"
			printf 'if ( %s ); then echo "@@ROOT %d 0"; else echo "@@ROOT %d $?"; fi\n' "${ROOT_CMDS[i]}" "$i" "$i"
		done
	} >"$f"
	{
		echo "----- comandi come amministratore ($1) -----"
		cat "$f"
		echo "-----"
	} >>"$LOG"
	if ((SIMULA)); then
		log "  [anteprima] come amministratore eseguirei:"
		for i in "${!ROOT_DESC[@]}"; do fatto "${ROOT_DESC[i]}"; done
		ROOT_CMDS=() ROOT_DESC=()
		return 0
	fi
	log "  $1: chiedo la password di amministratore"
	proto "ROOT $1"
	ROOT_ESITO=()
	if [[ ${PREFISSO_ROOT[0]:-false} != false ]]; then
		while IFS= read -r riga; do
			if [[ $riga =~ ^@@ROOT\ ([0-9]+)\ ([0-9]+)$ ]]; then
				ROOT_ESITO[BASH_REMATCH[1]]=${BASH_REMATCH[2]}
				((eseguiti++))
			else
				printf '%s\n' "$riga" | tee -a "$LOG"
			fi
		done < <("${PREFISSO_ROOT[@]}" "$(command -v bash)" "$f" 2>&1)
	fi
	if ((eseguiti == 0)); then
		avviso "$1: password di amministratore non inserita, $n operazioni saltate"
	else
		for i in "${!ROOT_DESC[@]}"; do
			if [[ ${ROOT_ESITO[i]:-x} == 0 ]]; then fatto "${ROOT_DESC[i]}"; else avviso "non riuscito: ${ROOT_DESC[i]}"; fi
		done
	fi
	ROOT_CMDS=() ROOT_DESC=()
}

crea_staging() {
	local d
	d=$(mktemp -d "$HOME/.migrazione-staging.XXXXXX") || return 1
	chmod 700 "$d"
	STAGING+=("$d")
	printf '%s\n' "$d"
}

pulizia() {
	local d
	for d in "$TMPD"/gnupg.*; do gpgconf --homedir "$d" --kill all >/dev/null 2>&1; done
	for d in "${STAGING[@]}"; do rm -rf -- "$d"; done
	[[ -n $TMPD && -d $TMPD ]] && rm -rf -- "$TMPD"
	if [[ -d $STATE_DIR ]]; then
		find "$STATE_DIR" -maxdepth 1 \( -name 'migrazione-*.log' -o -name 'resoconto-*.txt' \) -mtime +90 -delete 2>/dev/null
	fi
	((PLASMA_FERMATO)) && riavvia_plasma
}

# ------------------------------------------------------------- finestre semplici

scegli_ui() {
	if [[ -n ${MIGR_UI:-} ]]; then
		UI=$MIGR_UI
		return
	fi
	UI="tty"
	[[ -n ${DISPLAY:-}${WAYLAND_DISPLAY:-} ]] || return 0
	if [[ ${XDG_CURRENT_DESKTOP:-} == *KDE* ]] && command -v kdialog >/dev/null; then
		UI=kdialog
	elif command -v zenity >/dev/null; then
		UI=zenity
	elif command -v kdialog >/dev/null; then
		UI=kdialog
	fi
}

ui_info() {
	if ((SI)); then
		log "$1"
		return 0
	fi
	case $UI in
	kdialog) kdialog --title "$TITOLO" --msgbox "$1" 2>/dev/null ;;
	zenity) zenity --info --no-markup --title="$TITOLO" --width=560 --text="$1" 2>/dev/null ;;
	*)
		printf '\n%s\n\n[Invio per continuare] ' "$1" >&2
		read -r _
		;;
	esac
	return 0
}

ui_errore() {
	((SI)) && return 0
	case $UI in
	kdialog) kdialog --title "$TITOLO" --error "$1" 2>/dev/null ;;
	zenity) zenity --error --no-markup --title="$TITOLO" --width=560 --text="$1" 2>/dev/null ;;
	*)
		printf '\nERRORE: %s\n\n[Invio per continuare] ' "$1" >&2
		read -r _
		;;
	esac
	return 0
}

errore() {
	log "ERRORE: $*"
	proto "ERRORE $*"
	if ((AUTO)); then
		notifica "$TITOLO" "$*"
	else
		ui_errore "$*"
	fi
}

# ui_sino TESTO [s|n]: con --si restituisce la risposta predefinita.
ui_sino() {
	local def=${2:-s} r
	if ((SI)); then
		[[ $def == s ]]
		return
	fi
	case $UI in
	kdialog) kdialog --title "$TITOLO" --yesno "$1" 2>/dev/null ;;
	zenity) zenity --question --no-markup --title="$TITOLO" --width=560 --text="$1" 2>/dev/null ;;
	*)
		printf '\n%s [%s] ' "$1" "$([[ $def == s ]] && echo S/n || echo s/N)" >&2
		read -r r || return 1
		r=${r:-$def}
		[[ $r == [sSyY]* ]]
		;;
	esac
}

ui_menu() {
	local testo=$1 r i=1
	shift
	case $UI in
	kdialog) kdialog --title "$TITOLO" --menu "$testo" "$@" 2>/dev/null ;;
	zenity)
		zenity --list --title="$TITOLO" --text="$testo" --column=id --column=Scelta \
			--hide-column=1 --print-column=1 --hide-header --width=600 --height=400 "$@" 2>/dev/null
		;;
	*)
		local tags=()
		printf '\n%s\n' "$testo" >&2
		while (($#)); do
			tags+=("$1")
			printf '  %d) %s\n' "$i" "$2" >&2
			shift 2
			((i++))
		done
		printf 'Scelta (Invio per uscire): ' >&2
		read -r r || return 1
		[[ $r =~ ^[0-9]+$ ]] && ((r >= 1 && r <= ${#tags[@]})) || return 1
		printf '%s\n' "${tags[r - 1]}"
		;;
	esac
}

# ui_lista TESTO tag etichetta on|off [...]: stampa i tag scelti, uno per riga.
ui_lista() {
	local testo=$1
	shift
	if ((SI)); then
		while (($#)); do
			[[ $3 == on ]] && printf '%s\n' "$1"
			shift 3
		done
		return 0
	fi
	case $UI in
	kdialog)
		kdialog --title "$TITOLO" --geometry 860x620 --separate-output --checklist "$testo" "$@" 2>/dev/null
		;;
	zenity)
		local args=()
		while (($#)); do
			args+=("$([[ $3 == on ]] && echo TRUE || echo FALSE)" "$1" "$2")
			shift 3
		done
		zenity --list --checklist --title="$TITOLO" --text="$testo" --column=" " --column=id \
			--column=Voce --hide-column=2 --print-column=2 --separator=$'\n' \
			--width=860 --height=620 "${args[@]}" 2>/dev/null
		;;
	*)
		local tags=() etichette=() stati=() r n i nums
		while (($#)); do
			tags+=("$1")
			etichette+=("$2")
			stati+=("$3")
			shift 3
		done
		while :; do
			printf '\n%s\n' "$testo" >&2
			for i in "${!tags[@]}"; do
				printf '  %2d) [%s] %s\n' $((i + 1)) "$([[ ${stati[i]} == on ]] && echo x || echo ' ')" "${etichette[i]}" >&2
			done
			printf 'Numeri da attivare o disattivare (es. 2 5), Invio per confermare, q per annullare: ' >&2
			read -r r || return 1
			[[ $r == q ]] && return 1
			[[ -z $r ]] && break
			read -ra nums <<<"$r"
			for n in "${nums[@]}"; do
				[[ $n =~ ^[0-9]+$ ]] && ((n >= 1 && n <= ${#tags[@]})) || continue
				if [[ ${stati[n - 1]} == on ]]; then stati[n - 1]=off; else stati[n - 1]=on; fi
			done
		done
		for i in "${!tags[@]}"; do
			[[ ${stati[i]} == on ]] && printf '%s\n' "${tags[i]}"
		done
		;;
	esac
	return 0
}

ui_cartella() {
	local r
	((SI)) && return 1
	case $UI in
	kdialog) kdialog --title "$1" --getexistingdirectory "$2" 2>/dev/null ;;
	zenity) zenity --file-selection --directory --title="$1" --filename="$2/" 2>/dev/null ;;
	*)
		printf '\n%s\n' "$1" >&2
		read -r -e -i "$2" -p 'Cartella: ' r || return 1
		[[ -n $r ]] || return 1
		printf '%s\n' "$r"
		;;
	esac
}

ui_password() {
	local r
	if ((SI)); then
		[[ -n ${MIGR_PASSWORD:-} ]] || return 1
		printf '%s\n' "$MIGR_PASSWORD"
		return 0
	fi
	case $UI in
	kdialog) kdialog --title "$TITOLO" --password "$1" 2>/dev/null ;;
	zenity) zenity --entry --hide-text --title="$TITOLO" --text="$1" 2>/dev/null ;;
	*)
		read -r -s -p "$1: " r || return 1
		printf '\n' >&2
		printf '%s\n' "$r"
		;;
	esac
}

ui_testo() {
	((SI)) && return 0
	case $UI in
	kdialog) kdialog --title "$1" --textbox "$2" 860 620 2>/dev/null ;;
	zenity) zenity --text-info --title="$1" --filename="$2" --width=860 --height=620 2>/dev/null ;;
	*) ;;
	esac
	return 0
}

apri_in_terminale() {
	[[ -t 0 || -n ${MIGR_NEL_TERMINALE:-} ]] && return 0
	[[ -n ${DISPLAY:-}${WAYLAND_DISPLAY:-} ]] || return 0
	local cmd=(env MIGR_NEL_TERMINALE=1 bash "$SCRIPT" "$@") t elenco
	if [[ ${XDG_CURRENT_DESKTOP:-} == *KDE* ]]; then
		elenco=(konsole ptyxis gnome-terminal xfce4-terminal kitty alacritty foot wezterm xterm)
	else
		elenco=(ptyxis gnome-terminal konsole xfce4-terminal kitty alacritty foot wezterm xterm)
	fi
	for t in "${elenco[@]}"; do
		command -v "$t" >/dev/null || continue
		case $t in
		konsole | xterm | alacritty) exec "$t" -e "${cmd[@]}" ;;
		ptyxis) exec ptyxis --new-window -x -- "${cmd[@]}" ;;
		gnome-terminal) exec gnome-terminal -- "${cmd[@]}" ;;
		xfce4-terminal) exec xfce4-terminal -x "${cmd[@]}" ;;
		kitty | foot) exec "$t" "${cmd[@]}" ;;
		wezterm) exec wezterm start -- "${cmd[@]}" ;;
		esac
	done
}

# ------------------------------------------------------------- sistema

rileva_sistema() {
	local like
	DISTRO_ID=$(. /etc/os-release 2>/dev/null && printf '%s' "${ID:-sconosciuta}")
	DISTRO_NOME=$(. /etc/os-release 2>/dev/null && printf '%s' "${PRETTY_NAME:-${NAME:-Linux}}")
	like=$(. /etc/os-release 2>/dev/null && printf '%s %s' "${ID:-}" "${ID_LIKE:-}")
	case " $like " in
	*" arch "* | *cachyos* | *manjaro* | *endeavouros* | *garuda*) FAMIGLIA=arch ;;
	*" fedora "* | *rhel* | *centos* | *nobara* | *bazzite*) FAMIGLIA=fedora ;;
	*debian* | *ubuntu* | *mint* | *" pop "*) FAMIGLIA=debian ;;
	*suse*) FAMIGLIA=suse ;;
	*) FAMIGLIA=altro ;;
	esac
	ATOMICO=0
	if [[ -e /run/ostree-booted ]] && command -v rpm-ostree >/dev/null; then
		PKG=rpm-ostree
		ATOMICO=1
	elif command -v pacman >/dev/null; then
		PKG=pacman
	elif command -v dnf5 >/dev/null || command -v dnf >/dev/null; then
		PKG=dnf
	elif command -v apt-get >/dev/null; then
		PKG=apt
	elif command -v zypper >/dev/null; then
		PKG=zypper
		command -v transactional-update >/dev/null && ATOMICO=1
	else
		PKG=nessuno
	fi
	AUR=""
	command -v paru >/dev/null && AUR=paru
	[[ -z $AUR ]] && command -v yay >/dev/null && AUR=yay
	HOME_REALE=$(readlink -f "$HOME")
	SHELL_LOGIN=$(getent passwd "$UTENTE" | cut -d: -f7)
	DESKTOP=${XDG_CURRENT_DESKTOP:-}
	if [[ -z $DESKTOP ]]; then
		command -v plasmashell >/dev/null && DESKTOP=KDE
		[[ -z $DESKTOP ]] && command -v gnome-shell >/dev/null && DESKTOP=GNOME
	fi
	PY_VERSIONE=$(python3 -c 'import sys; print("%d.%d" % sys.version_info[:2])' 2>/dev/null)
}

versione_desktop() {
	if command -v plasmashell >/dev/null; then
		plasmashell --version 2>/dev/null | awk '{ print $2; exit }'
	elif command -v gnome-shell >/dev/null; then
		gnome-shell --version 2>/dev/null | awk '{ print $NF; exit }'
	fi
}

ha_nvidia() { command -v lspci >/dev/null && grep -qi nvidia <<<"$(grep -Ei 'vga|3d|display' <<<"$(lspci 2>/dev/null)")"; }

dnf_cmd() { command -v dnf5 >/dev/null && echo dnf5 || echo dnf; }

colonna_famiglia() {
	case $1 in
	fedora) echo 1 ;; arch) echo 2 ;; debian) echo 3 ;; suse) echo 4 ;; *) echo 0 ;;
	esac
}

mappa_pacchetto() {
	local cd ca r=""
	[[ $1 == "$2" ]] && { printf '%s\n' "$3"; return; }
	cd=$(colonna_famiglia "$1")
	ca=$(colonna_famiglia "$2")
	if ((cd && ca)); then
		r=$(awk -v c="$cd" -v t="$ca" -v n="$3" 'NF >= 4 && $c == n { print $t; exit }' <<<"$TABELLA_PACCHETTI")
	fi
	printf '%s\n' "${r:-$3}"
}

pacchetto_strumento() {
	local c
	c=$(colonna_famiglia "$2")
	((c)) || { printf '%s\n' "$1"; return; }
	awk -v k="$1" -v c="$((c + 1))" 'NF >= 5 && $1 == k { print $c; exit }' <<<"$TABELLA_STRUMENTI"
}

pkg_installato() {
	case $PKG in
	pacman) pacman -T "$1" >/dev/null 2>&1 ;;
	dnf | rpm-ostree | zypper) rpm -q --whatprovides "$1" >/dev/null 2>&1 ;;
	apt) [[ $(dpkg-query -W -f='${Status}' "$1" 2>/dev/null) == *"ok installed"* ]] ;;
	*) return 1 ;;
	esac
}

pkg_disponibile() {
	local p
	case $PKG in
	pacman) pacman -Sp --print-format %n "$1" >/dev/null 2>&1 ;;
	dnf | rpm-ostree)
		command -v dnf5 >/dev/null || command -v dnf >/dev/null || return 0
		[[ -n $("$(dnf_cmd)" -q repoquery --whatprovides "$1" 2>/dev/null) ]]
		;;
	apt)
		p=$(apt-cache policy "$1" 2>/dev/null)
		[[ $p == *"Candidate:"* && $p != *"Candidate: (none)"* ]]
		;;
	zypper) zypper -q --no-refresh search -x "$1" >/dev/null 2>&1 ;;
	*) return 1 ;;
	esac
}

aur_disponibile() { [[ -n $AUR ]] && "$AUR" -Si "$1" >/dev/null 2>&1; }

proprietario_pacchetto() {
	case $PKG in
	rpm-ostree | dnf | zypper) rpm -qf --quiet -- "$1" 2>/dev/null ;;
	pacman) pacman -Qqo -- "$1" >/dev/null 2>&1 ;;
	apt) dpkg -S -- "$1" >/dev/null 2>&1 ;;
	*) return 1 ;;
	esac
}

# Accoda l'installazione di pacchetti; se il blocco fallisce li riprova uno
# alla volta, così un nome sbagliato non blocca gli altri.
accoda_pacchetti() {
	(($#)) || return 0
	local l
	l=$(printf '%q ' "$@")
	case $PKG in
	pacman) root_accoda_sh "installazione di $*" "pacman -Syu --needed --noconfirm $l || { r=0; for p in $l; do pacman -S --needed --noconfirm \"\$p\" || r=1; done; exit \$r; }" ;;
	dnf) root_accoda_sh "installazione di $*" "$(dnf_cmd) install -y $l || { r=0; for p in $l; do $(dnf_cmd) install -y \"\$p\" || r=1; done; exit \$r; }" ;;
	rpm-ostree)
		root_accoda_sh "installazione di $* (attiva dal prossimo riavvio)" "rpm-ostree install --idempotent --allow-inactive $l"
		RIAVVIO_CONSIGLIATO=1
		;;
	apt) root_accoda_sh "installazione di $*" "apt-get install -y $l || { r=0; for p in $l; do apt-get install -y \"\$p\" || r=1; done; exit \$r; }" ;;
	zypper) root_accoda_sh "installazione di $*" "zypper --non-interactive install $l || { r=0; for p in $l; do zypper --non-interactive install \"\$p\" || r=1; done; exit \$r; }" ;;
	*) avviso "gestore di pacchetti non riconosciuto: installa a mano $*" ;;
	esac
}

gestore_container() {
	if command -v podman >/dev/null; then
		echo podman
	elif command -v docker >/dev/null; then
		echo docker
	else
		return 1
	fi
}

tag_container() {
	local n
	n=$(printf '%s' "$1" | tr '[:upper:]' '[:lower:]' | tr -c 'a-z0-9._-' '-')
	printf 'localhost/migrazione-%s:latest\n' "$n"
}

elenca_container() {
	local m fmt
	m=$(gestore_container) || return 0
	fmt="{{.Names}}"$'\t'"{{.Image}}"
	"$m" ps -a --filter label=manager=distrobox --format "$fmt" 2>/dev/null |
		awk -F'\t' 'NF >= 2 { print $1 "\t" $2 "\t0" }'
	if sudo -n true 2>/dev/null; then
		sudo -n "$m" ps -a --filter label=manager=distrobox --format "$fmt" 2>/dev/null |
			awk -F'\t' 'NF >= 2 { print $1 "\t" $2 "\t1" }'
	fi
}

disco_di() {
	local src
	src=$(findmnt -no SOURCE -T "$1" 2>/dev/null)
	src=${src%%\[*}
	[[ $src == /dev/* ]] || return 0
	lsblk -nrso NAME,TYPE "$src" 2>/dev/null | awk '$2 == "disk" { print $1; exit }'
}

modo_per_fs() {
	case $1 in
	vfat | msdos | fat) echo fat ;;
	ext2 | ext3 | ext4 | btrfs | xfs | f2fs | bcachefs | zfs | jfs | reiserfs | nilfs2 | nfs | nfs4 | tmpfs | overlay) echo specchio ;;
	*) echo archivio ;;
	esac
}

cartella_iniziale() {
	local d
	if [[ -n ${S_DEST:-} && -d ${S_DEST:-} ]]; then
		printf '%s\n' "$S_DEST"
		return
	fi
	for d in /run/media/"$UTENTE"/* /media/"$UTENTE"/* /var/mnt/* /mnt/*; do
		mountpoint -q "$d" 2>/dev/null && { printf '%s\n' "$d"; return; }
	done
	printf '%s\n' "$HOME"
}

nome_app() {
	local f n lingua=${LANG%%_*}
	for f in /var/lib/flatpak/exports/share/applications/"$1".desktop \
		"${XDG_DATA_HOME:-$HOME/.local/share}"/flatpak/exports/share/applications/"$1".desktop; do
		[[ -f $f ]] || continue
		n=$(awk -F= -v l="Name[$lingua]" '
			/^\[/ { dentro = ($0 == "[Desktop Entry]"); next }
			dentro && $1 == l { loc = substr($0, length(l) + 2) }
			dentro && $1 == "Name" && base == "" { base = substr($0, 6) }
			END { print (loc != "" ? loc : base) }' "$f")
		[[ -n $n ]] && { printf '%s' "$n"; return; }
	done
	printf '%s' "$1"
}

dirs_steam() {
	local d
	for d in .local/share/Steam .steam/debian-installation; do
		[[ -d $HOME/$d && ! -L $HOME/$d ]] && printf '%s\n' "$d"
	done
}

# ------------------------------------------------------------- piani

leggi_piano() {
	local tipo a b
	P_CAT=() P_VOCE=() P_ESCL=()
	while IFS=$'\t' read -r tipo a b; do
		case $tipo in
		azione) P_AZIONE=$a ;;
		dest) P_DEST=$a ;;
		da) P_DA=$a ;;
		segreti) P_SEGRETI=$a ;;
		anteprima) P_ANTEPRIMA=$a ;;
		categoria) P_CAT[$a]=1 ;;
		voce) P_VOCE["$a|$b"]=1 ;;
		escluso) P_ESCL["$a|$b"]=1 ;;
		esac
	done <"$1"
}

cat_sel() { [[ -n ${P_CAT[$1]:-} ]]; }
sel() { cat_sel "$1" && [[ -n ${P_VOCE["$1|$2"]:-} ]]; }
voci_di() {
	local k
	cat_sel "$1" || return 0
	for k in "${!P_VOCE[@]}"; do
		[[ $k == "$1|"* ]] && printf '%s\n' "${k#*|}"
	done | sort
}
esclusi_di() {
	local k
	for k in "${!P_ESCL[@]}"; do
		[[ $k == "$1|"* ]] && printf '%s\n' "${k#*|}"
	done | sort
}

# Costruisce un piano dalle voci predefinite dell'inventario, tenendo conto
# delle scelte salvate (voci scelte o escluse l'ultima volta).
piano_predefinito() { # inventario piano [scelte]
	local inv=$1 out=$2 salvate=${3:-} tipo a b c d e p
	local -A s_cat=() s_voce=() s_escl=()
	local con_scelte=0
	if [[ -n $salvate && -f $salvate ]]; then
		con_scelte=1
		while IFS=$'\t' read -r tipo a b; do
			case $tipo in
			categoria) s_cat[$a]=1 ;;
			voce) s_voce["$a|$b"]=1 ;;
			escluso) s_escl["$a|$b"]=1 ;;
			esac
		done <"$salvate"
	fi
	: >"$out"
	while IFS=$'\t' read -r tipo a b c d e p _; do
		case $tipo in
		C)
			if ((con_scelte)); then
				[[ -n ${s_cat[$a]:-} ]] && printf 'categoria\t%s\n' "$a" >>"$out"
			elif [[ $c == 1 ]]; then
				printf 'categoria\t%s\n' "$a" >>"$out"
			fi
			;;
		V)
			[[ $e == -1 ]] && continue
			if [[ -n ${s_escl["$a|$b"]:-} ]]; then
				printf 'escluso\t%s\t%s\n' "$a" "$b" >>"$out"
			elif [[ -n ${s_voce["$a|$b"]:-} || $e == 1 ]]; then
				printf 'voce\t%s\t%s\n' "$a" "$b" >>"$out"
			else
				printf 'escluso\t%s\t%s\n' "$a" "$b" >>"$out"
			fi
			;;
		esac
	done <"$inv"
}

# ------------------------------------------------------------- cifratura

gpg_home() {
	if [[ -z $GNUPG_TMP ]]; then
		GNUPG_TMP=$(mktemp -d "$TMPD/gnupg.XXXXXX")
		chmod 700 "$GNUPG_TMP"
	fi
}

gpg_cifra() {
	gpg --homedir "$GNUPG_TMP" --batch --yes --quiet --no-symkey-cache --pinentry-mode loopback \
		--passphrase-fd 3 --symmetric --cipher-algo AES256 -o "$1" 3<<<"$PASSWORD"
}

gpg_decifra() {
	gpg --homedir "$GNUPG_TMP" --batch --quiet --no-symkey-cache --pinentry-mode loopback \
		--passphrase-fd 3 -d "$1" 3<<<"$PASSWORD" 2>>"$LOG"
}

copia_cifrata() {
	local f
	for f in "$BK/segreti.tar.gpg" "$BK/rete.tar.gpg"; do
		[[ -f $f ]] && { printf '%s\n' "$f"; return 0; }
	done
	return 1
}

verifica_password() { gpg_decifra "$1" >/dev/null; }

chiedi_protezione() {
	local p1 p2
	if [[ -n ${MIGR_PASSWORD:-} ]]; then
		PASSWORD=$MIGR_PASSWORD
		P_SEGRETI=cifrati
		return 0
	fi
	if ((SI)); then
		P_SEGRETI=in_chiaro
		return 0
	fi
	if ! command -v gpg >/dev/null; then
		ui_sino "gpg non è installato: chiavi, password e connessioni verrebbero salvate senza cifratura. Continuo?" n || return 1
		P_SEGRETI=in_chiaro
		return 0
	fi
	if ui_sino "Cifro chiavi, password salvate e dati di rete con una password scelta da te?

È consigliato: sono dati sensibili. La password ti servirà per il ripristino." s; then
		while :; do
			p1=$(ui_password "Password per cifrare chiavi e password (almeno 8 caratteri)") || return 1
			if ((${#p1} < 8)); then
				ui_errore "La password deve avere almeno 8 caratteri."
				continue
			fi
			p2=$(ui_password "Ripeti la password") || return 1
			[[ $p1 == "$p2" ]] && break
			ui_errore "Le due password non coincidono."
		done
		PASSWORD=$p1
		P_SEGRETI=cifrati
	else
		P_SEGRETI=in_chiaro
	fi
}

chiedi_password_ripristino() {
	local f prova
	f=$(copia_cifrata) || return 0
	[[ -n $PASSWORD ]] && verifica_password "$f" && return 0
	if [[ -n ${MIGR_PASSWORD:-} ]]; then
		PASSWORD=$MIGR_PASSWORD
		verifica_password "$f" && return 0
		errore "La password non apre la parte cifrata della copia."
		return 1
	fi
	((SI)) && return 1
	for prova in 1 2 3; do
		PASSWORD=$(ui_password "Password usata per cifrare chiavi e password della copia") || return 1
		verifica_password "$f" && return 0
		ui_errore "Password errata (tentativo $prova di 3)."
	done
	return 1
}

# ------------------------------------------------------------- scelte salvate

carica_scelte() {
	S_DEST="" S_DEST_MONTAGGIO="" S_SEGRETI_AUTO=salta S_FREQUENZA=weekly
	local tipo a
	[[ -f $SCELTE ]] || return 0
	while IFS=$'\t' read -r tipo a _; do
		case $tipo in
		dest) S_DEST=$a ;;
		montaggio) S_DEST_MONTAGGIO=$a ;;
		segreti_auto) S_SEGRETI_AUTO=$a ;;
		frequenza) S_FREQUENZA=$a ;;
		esac
	done <"$SCELTE"
}

salva_scelte() { # piano
	local k
	mkdir -p "$CONF_DIR"
	{
		printf 'dest\t%s\n' "$P_DEST"
		printf 'montaggio\t%s\n' "$(findmnt -no TARGET -T "$P_DEST" 2>/dev/null)"
		printf 'segreti_auto\t%s\n' "${S_SEGRETI_AUTO:-salta}"
		printf 'frequenza\t%s\n' "${S_FREQUENZA:-weekly}"
		for k in "${!P_CAT[@]}"; do printf 'categoria\t%s\n' "$k"; done
		for k in "${!P_VOCE[@]}"; do printf 'voce\t%s\t%s\n' "${k%%|*}" "${k#*|}"; done
		for k in "${!P_ESCL[@]}"; do printf 'escluso\t%s\t%s\n' "${k%%|*}" "${k#*|}"; done
	} >"$SCELTE.nuovo" && mv -f -- "$SCELTE.nuovo" "$SCELTE"
}

# ------------------------------------------------------------- inventario per l'esportazione

top_escluso() {
	[[ $TOP_ESCLUSI == *[[:space:]]"$1"[[:space:]]* ]] && return 0
	case $1 in
	.xsession-errors* | .bash_history-*.tmp | .Trash-* | .migrazione-staging*) return 0 ;;
	esac
	return 1
}

radici_config() {
	local n s
	printf '%s\n' .config .local
	for n in "$HOME"/.[!.]* "$HOME"/..?*; do
		n=${n##*/}
		case $n in .config | .local) continue ;; esac
		top_escluso "$n" && continue
		printf '%s\n' "$n"
	done
	while IFS='|' read -r _ _ _ _ _ s; do
		[[ $s != - && -n $s && -d $HOME/$s ]] && printf '%s\n' "$s"
	done <<<"$TABELLA_PROFILI"
}

elementi_config() {
	local r e e2 rel rel2
	local -A escl=()
	while IFS= read -r e; do
		e=${e#/}
		e=${e%/}
		[[ -n $e ]] && escl[$e]=1
	done <<<"$ESCLUSI_CONFIG"
	while IFS= read -r r; do
		case $r in
		.config)
			for e in "$HOME"/.config/* "$HOME"/.config/.[!.]*; do
				rel=${e#"$HOME"/}
				[[ -z ${escl[$rel]:-} ]] && printf '%s\n' "$rel"
			done
			;;
		.local)
			for e in "$HOME"/.local/* "$HOME"/.local/.[!.]*; do
				rel=${e#"$HOME"/}
				if [[ $rel == .local/share ]]; then
					for e2 in "$HOME"/.local/share/* "$HOME"/.local/share/.[!.]*; do
						rel2=${e2#"$HOME"/}
						[[ -z ${escl[$rel2]:-} ]] && printf '%s\n' "$rel2"
					done
				elif [[ -z ${escl[$rel]:-} ]]; then
					printf '%s\n' "$rel"
				fi
			done
			;;
		*) [[ -z ${escl[$r]:-} ]] && printf '%s\n' "$r" ;;
		esac
	done < <(radici_config)
}

inv_destinazioni() {
	local t f s libero totale etichetta dev_root dev_home disco_home d
	local -A visti=()
	dev_root=$(findmnt -no SOURCE / 2>/dev/null)
	dev_root=${dev_root%%\[*}
	dev_home=$(findmnt -no SOURCE -T "$HOME" 2>/dev/null)
	dev_home=${dev_home%%\[*}
	disco_home=$(disco_di "$HOME")
	while read -r t f s; do
		t=$(printf '%b' "$t")
		s=${s%%\[*}
		[[ $s == /dev/* && $s != "$dev_root" && $s != "$dev_home" ]] || continue
		case $t in /boot | /boot/* | /efi | /sysroot* | /run/credentials* | /var/lib/* | /snap/*) continue ;; esac
		[[ -n ${visti[$s]:-} ]] && continue
		visti[$s]=1
		read -r libero totale < <(df -B1 --output=avail,size -- "$t" 2>/dev/null | tail -n 1)
		etichetta=$(lsblk -no LABEL "$s" 2>/dev/null | head -n 1)
		[[ -n $etichetta ]] || etichetta=${t##*/}
		d=0
		[[ -n $disco_home && $(disco_di "$t") == "$disco_home" ]] && d=1
		rec D "$t" "$f" "${libero:-0}" "${totale:-0}" "$etichetta" "$(modo_per_fs "$f")" "$d"
	done < <(findmnt -rn -o TARGET,FSTYPE,SOURCE 2>/dev/null)
}

inv_config() {
	local dim=$1 e n tot=0
	rec C config "${CAT_NOME[config]}" 1 "${CAT_DESC[config]}"
	if ((dim)); then
		while IFS= read -r e; do
			n=$(du -sb "${DU_ESCLUSI[@]}" -- "$HOME/$e" 2>/dev/null | awk '{ print $1 }')
			n=${n:-0}
			if ((n >= SOGLIA_GRANDE)); then
				rec V config "$e" "~/$e" "$n" 1 "Elemento grande delle impostazioni: deselezionalo se sul nuovo sistema non ti serve."
			else
				tot=$((tot + n))
			fi
		done < <(elementi_config)
	fi
	rec V config _resto "Tutte le altre impostazioni (desktop, terminale, programmi)" "$tot" 1 "Configurazioni di KDE o GNOME, del terminale e dei programmi, file nascosti della home."
}

inv_flatpak() {
	local dim=$1 inst d id n p nota
	[[ -d $HOME/.var/app ]] || return 0
	rec C flatpak "${CAT_NOME[flatpak]}" 1 "${CAT_DESC[flatpak]}"
	inst=$(flatpak list --app --columns=application 2>/dev/null)
	for d in "$HOME"/.var/app/*/; do
		id=${d%/}
		id=${id##*/}
		if in_righe "$id" "$inst"; then
			p=1
			nota="$id"
		else
			p=0
			nota="$id: app non più installata, restano solo i dati."
		fi
		n=0
		if ((dim)); then
			n=$(($(dimensione "$d") - $(dimensione "$d/cache") - $(dimensione "$d/.local/share/Steam/steamapps/common")))
			((n < 0)) && n=0
		fi
		rec V flatpak "$id" "$(nome_app "$id")" "$n" "$p" "$nota"
	done
}

inv_segreti() {
	local dim=$1 r n
	rec C segreti "${CAT_NOME[segreti]}" 1 "${CAT_DESC[segreti]}"
	for r in "${SEGRETI_RADICI[@]}"; do
		[[ -e $HOME/$r ]] || continue
		n=0
		((dim)) && n=$(dimensione "$HOME/$r")
		rec V segreti "$r" "${SEGRETI_NOME[$r]:-$r} (~/$r)" "$n" 1 ""
	done
}

servizio_attivo() { systemctl is-enabled -q "$1" 2>/dev/null; }

inv_rete() {
	local n mac
	rec C rete "${CAT_NOME[rete]}" 1 "${CAT_DESC[rete]}"
	if [[ -d /etc/NetworkManager ]] && command -v nmcli >/dev/null; then
		n=$(nmcli -t -f TYPE connection show 2>/dev/null | grep -cvE '^(loopback|bridge|tun)$')
		rec V rete wifi "Connessioni di rete salvate ($n: Wi-Fi, VPN, cablate)" 0 1 "Con le password delle reti Wi-Fi e le configurazioni VPN."
	fi
	if command -v bluetoothctl >/dev/null; then
		mac=$(timeout 5 bluetoothctl list 2>/dev/null | awk '/^Controller/ { print $2; exit }')
		n=$(timeout 5 bluetoothctl devices Paired 2>/dev/null | grep -c '^Device')
		if [[ -n $mac ]] || ((n)); then
			rec V rete bluetooth "Dispositivi Bluetooth associati ($n)" 0 1 "Funziona sullo stesso computer: cuffie e controller restano associati senza rifare l'abbinamento."
		fi
	fi
	if compgen -G "/etc/ssh/ssh_host_*_key.pub" >/dev/null; then
		n=0
		servizio_attivo sshd.service || servizio_attivo ssh.service && n=1
		rec V rete sshhost "Identità SSH di questo computer" 0 "$n" "Chi si collega a questo computer via SSH non vedrà l'avviso di identità cambiata."
	fi
	if [[ -d /var/lib/tailscale ]]; then
		rec V rete tailscale "Identità Tailscale del computer" 0 1 "Il computer mantiene nome e indirizzo nella tua rete Tailscale."
	fi
	if command -v lpstat >/dev/null; then
		n=$(lpstat -v 2>/dev/null | grep -c '^device for')
		((n)) && rec V rete stampanti "Stampanti configurate ($n)" 0 1 "Configurazione di CUPS e driver PPD."
	fi
	if [[ -d /var/lib/iwd ]] && servizio_attivo iwd.service && ! servizio_attivo NetworkManager.service; then
		rec V rete iwd "Reti Wi-Fi di iwd" 0 1 ""
	fi
}

inv_giochi() {
	local dim=$1 d n
	rec C giochi "${CAT_NOME[giochi]}" 1 "${CAT_DESC[giochi]}"
	while IFS= read -r d; do
		n=0
		((dim)) && n=$(($(dimensione "$HOME/$d") - $(dimensione "$HOME/$d/steamapps/common" "$HOME/$d/steamapps/shadercache" "$HOME/$d/steamapps/workshop")))
		((n < 0)) && n=0
		rec V giochi "$d" "Steam: impostazioni, salvataggi, prefix di Proton (~/$d)" "$n" 1 "Senza i giochi installati, che sono una voce a parte."
	done < <(dirs_steam)
	for d in .local/share/lutris .local/share/wineprefixes .local/share/umu .wine; do
		[[ -e $HOME/$d ]] || continue
		n=0
		((dim)) && n=$(dimensione "$HOME/$d")
		rec V giochi "$d" "~/$d" "$n" 1 ""
	done
}

inv_steamgiochi() {
	local dim=$1 d n
	rec C steamgiochi "${CAT_NOME[steamgiochi]}" 0 "${CAT_DESC[steamgiochi]}"
	{
		dirs_steam
		[[ -d $HOME/.var/app/com.valvesoftware.Steam/.local/share/Steam ]] && echo .var/app/com.valvesoftware.Steam/.local/share/Steam
	} | while IFS= read -r d; do
		[[ -d $HOME/$d/steamapps/common ]] || continue
		n=0
		((dim)) && n=$(dimensione "$HOME/$d/steamapps/common" "$HOME/$d/steamapps/workshop")
		rec V steamgiochi "$d/steamapps" "Giochi installati in ~/$d" "$n" 0 "Evita di riscaricarli, ma occupano molto spazio."
	done
}

inv_cartelle() {
	local dim=$1 d nome n nota sciolti=0
	rec C cartelle "${CAT_NOME[cartelle]}" 1 "${CAT_DESC[cartelle]}"
	for d in "$HOME"/*; do
		nome=${d##*/}
		if [[ -d $d && ! -L $d ]]; then
			[[ $nome == snap ]] && continue
			n=0
			((dim)) && n=$(du -sb -- "$d" 2>/dev/null | awk '{ print $1 }')
			nota=""
			case $nome in
			Nextcloud* | ownCloud* | Dropbox | OneDrive* | pCloud* | MEGA* | "Google Drive" | kDrive*) nota="Probabilmente già sincronizzata online: puoi anche riscaricarla." ;;
			esac
			rec V cartelle "$nome" "$nome" "${n:-0}" 1 "$nota"
		else
			((sciolti++))
		fi
	done
	((sciolti)) && rec V cartelle _sciolti "File sciolti nella home ($sciolti)" 0 1 ""
}

inv_container() {
	local m nome img root v n
	m=$(gestore_container) || return 0
	rec C container "${CAT_NOME[container]}" 1 "${CAT_DESC[container]}"
	while IFS=$'\t' read -r nome img root; do
		[[ -n $nome && $root == 0 ]] || continue
		rec V container "img:$nome" "Container $nome, con i programmi installati ($img)" 0 0 "Senza questa voce il container viene ricreato vuoto dall'immagine originale."
	done < <(elenca_container)
	if [[ $m == podman ]]; then
		while IFS= read -r v; do
			[[ -n $v ]] || continue
			if [[ $v =~ ^[0-9a-f]{64}$ ]]; then
				rec V container "vol:$v" "Volume anonimo ${v:0:12}" 0 0 "Volume creato automaticamente da un container."
			else
				rec V container "vol:$v" "Volume $v" 0 1 "Dati di un container (per esempio un database)."
			fi
		done < <(podman volume ls --format '{{.Name}}' 2>/dev/null)
	fi
}

inventario_esportazione() { # [0 = senza dimensioni]
	local dim=${1:-1}
	rec I host "$HOST"
	rec I distro "$DISTRO_NOME"
	rec I desktop "${DESKTOP:-sconosciuto}"
	rec I pacchetti "$PKG"
	rec I home "$HOME"
	inv_config "$dim"
	command -v flatpak >/dev/null && inv_flatpak "$dim"
	inv_segreti "$dim"
	inv_rete
	inv_giochi "$dim"
	inv_steamgiochi "$dim"
	inv_cartelle "$dim"
	inv_container
}

# ------------------------------------------------------------- selezione dei file

scrivi_esclusi() {
	local f=$1 b
	shift
	: >"$f"
	for b; do [[ -n $b ]] && printf '%s\n' "$b" >>"$f"; done
	[[ -n $DEST_ESCLUSIONE ]] && printf '%s\n' "$DEST_ESCLUSIONE" >>"$f"
	return 0
}

prepara_categoria() {
	local c=$1 r id tenute=() extra=()
	RADICI=()
	ESC=$TMPD/esclusi-$c
	case $c in
	config)
		if sel config _resto; then
			mapfile -t RADICI < <(radici_config)
			while IFS= read -r id; do
				[[ -n $id && $id != _resto ]] && extra+=("/$id")
			done < <(esclusi_di config)
		else
			while IFS= read -r id; do
				[[ -n $id && $id != _resto ]] && RADICI+=("$id")
			done < <(voci_di config)
		fi
		scrivi_esclusi "$ESC" "$ESCLUSI_CONFIG" "$ESCLUSI_CACHE" "${extra[@]}"
		;;
	flatpak)
		while IFS= read -r id; do [[ -n $id ]] && RADICI+=(".var/app/$id"); done < <(voci_di flatpak)
		scrivi_esclusi "$ESC" "/.var/app/*/cache/" "$ESCLUSI_CACHE" "$ESCLUSI_STEAM"
		;;
	segreti)
		mapfile -t RADICI < <(voci_di segreti)
		scrivi_esclusi "$ESC" "$ESCLUSI_SEGRETI"
		;;
	giochi)
		mapfile -t RADICI < <(voci_di giochi)
		scrivi_esclusi "$ESC" "$ESCLUSI_STEAM"
		;;
	steamgiochi)
		mapfile -t RADICI < <(voci_di steamgiochi)
		scrivi_esclusi "$ESC" "$ESCLUSI_STEAMGIOCHI"
		;;
	cartelle)
		while IFS= read -r id; do [[ -n $id && $id != _sciolti ]] && RADICI+=("$id"); done < <(voci_di cartelle)
		if sel cartelle _sciolti; then
			for r in "$HOME"/*; do
				[[ -d $r && ! -L $r ]] || RADICI+=("${r##*/}")
			done
		fi
		scrivi_esclusi "$ESC" ".Trash-*/"
		;;
	esac
	for r in "${RADICI[@]}"; do
		[[ -n $r && (-e $HOME/$r || -L $HOME/$r) ]] && tenute+=("$r")
	done
	RADICI=("${tenute[@]}")
}

pulisci_radici_rimosse() {
	local base=$1 r p g e rel
	shift
	local -A tieni=() genitori=()
	for r; do
		tieni[$r]=1
		p=$r
		while [[ $p == */* ]]; do
			p=${p%/*}
			tieni[$p]=1
		done
		if [[ $r == */* ]]; then genitori[${r%/*}]=1; else genitori[.]=1; fi
	done
	for g in "${!genitori[@]}"; do
		for e in "$base/$g"/* "$base/$g"/.[!.]* "$base/$g"/..?*; do
			rel=${e#"$base/"}
			rel=${rel#./}
			[[ -n ${tieni[$rel]:-} ]] && continue
			rm -rf -- "$e"
			log "  tolto dalla copia: $rel"
		done
	done
}

# rsync con avanzamento: nel terminale lo mostra, per l'interfaccia completa
# lo converte in righe @@PERC.
rsync_avanzamento() {
	local rc
	if ((PROTOCOLLO)); then
		rsync --info=progress2 --no-inc-recursive "$@" 2> >(tee -a "$LOG" >&2) |
			tr '\r' '\n' | awk '{ for (i = 1; i <= NF; i++) if ($i ~ /^[0-9]+%$/) { p = $i; sub(/%/, "", p); if (p != u) { print "@@PERC " p; fflush(); u = p } } }'
		rc=${PIPESTATUS[0]}
	elif [[ -t 1 ]]; then
		rsync --info=progress2 "$@" 2> >(tee -a "$LOG" >&2)
		rc=$?
	else
		rsync "$@" 2> >(tee -a "$LOG" >&2)
		rc=$?
	fi
	return "$rc"
}

# ------------------------------------------------------------- esportazione

stima_categoria() {
	local c=$1 r src=() dst campo
	prepara_categoria "$c"
	((${#RADICI[@]})) || { echo 0; return; }
	for r in "${RADICI[@]}"; do src+=("$HOME/./$r"); done
	if [[ $MODO == specchio ]]; then
		dst=$BK/dati/$c/
		campo="Total transferred file size"
	else
		dst=$TMPD/vuota/
		mkdir -p "$dst"
		campo="Total file size"
	fi
	LC_ALL=C rsync -aRSn --no-h --stats --exclude-from="$ESC" "${src[@]}" "$dst" 2>/dev/null |
		awk -F': ' -v k="$campo" '$1 == k { gsub(/[^0-9]/, "", $2); print $2 + 0; exit }'
}

archivia() {
	local c=$1
	local vuota=$TMPD/vuota lista=$TMPD/lista-$c est=tar comp=() rc trc out
	shift
	mkdir -p "$vuota" "$BK/archivi"
	LC_ALL=C rsync -aRSn -8 --out-format='%n' --exclude-from="$ESC" "$@" "$vuota/" >"$lista" 2>>"$LOG"
	rc=$?
	((rc == 0 || rc == 23 || rc == 24)) || return "$rc"
	if command -v zstd >/dev/null; then
		est=tar.zst
		comp=(-I 'zstd -T0 -3 -q')
	fi
	out=$BK/archivi/$c.$est
	log "  creo l'archivio ${out##*/}..."
	tar -C "$HOME" -cSf "$out.parziale" "${comp[@]}" --no-recursion --verbatim-files-from -T "$lista" 2>>"$LOG"
	trc=$?
	if ((trc > 1)); then
		rm -f -- "$out.parziale"
		return 2
	fi
	rm -f -- "$BK/archivi/$c.tar" "$BK/archivi/$c.tar.zst"
	mv -f -- "$out.parziale" "$out"
	((rc)) && return "$rc"
	((trc)) && return 24
	return 0
}

scrivi_voci_stato() { # categoria: salva etichette e dimensioni delle voci copiate
	local c=$1 tipo a b l n _r
	[[ -f $TMPD/inventario ]] || return 0
	while IFS=$'\t' read -r tipo a b l n _r; do
		[[ $tipo == V && $a == "$c" ]] && sel "$c" "$b" && printf '%s\t%s\t%s\n' "$b" "$l" "$n"
	done <"$TMPD/inventario" >"$BK/stato/$c.voci"
}

copia_categoria() {
	local c=$1 r src=() rc
	prepara_categoria "$c"
	titolo "${CAT_NOME[$c]}"
	if ((${#RADICI[@]} == 0)); then
		log "  niente da copiare"
		return 0
	fi
	for r in "${RADICI[@]}"; do src+=("$HOME/./$r"); done
	if [[ $MODO == specchio ]]; then
		mkdir -p "$BK/dati/$c"
		rsync_avanzamento -aRS --delete --delete-excluded --exclude-from="$ESC" "${src[@]}" "$BK/dati/$c/"
		rc=$?
		if ((rc == 0 || rc == 23 || rc == 24)); then
			pulisci_radici_rimosse "$BK/dati/$c" "${RADICI[@]}"
			rm -f -- "$BK/archivi/$c.tar" "$BK/archivi/$c.tar.zst"
		fi
	else
		archivia "$c" "${src[@]}"
		rc=$?
		((rc == 0 || rc == 23 || rc == 24)) && rm -rf -- "${BK:?}/dati/$c"
	fi
	case $rc in
	0) fatto "$(nome_breve "$c")" ;;
	23 | 24) avviso "$(nome_breve "$c"): alcuni file non sono stati copiati (permessi o file cambiati durante la copia), vedi il registro" ;;
	*)
		avviso "$(nome_breve "$c"): copia non riuscita (codice $rc)"
		return 1
		;;
	esac
	printf '%s\n' "${RADICI[@]}" >"$BK/stato/$c.radici"
	scrivi_voci_stato "$c"
	date '+%F %T' >"$BK/stato/$c.ok"
}

esporta_segreti() {
	local out=$BK/segreti.tar.gpg st
	case $P_SEGRETI in
	in_chiaro)
		copia_categoria segreti && rm -f -- "$BK/segreti.tar.gpg"
		return
		;;
	cifrati) ;;
	*)
		titolo "${CAT_NOME[segreti]}"
		log "  escluse da questa copia (resta valida la copia precedente)"
		return 0
		;;
	esac
	prepara_categoria segreti
	titolo "${CAT_NOME[segreti]} (cifrate)"
	if ((${#RADICI[@]} == 0)); then
		log "  nessuna chiave trovata"
		return 0
	fi
	tar -C "$HOME" -cf - --exclude='.gnupg/S.*' --exclude='*.lock' -- "${RADICI[@]}" 2>>"$LOG" |
		gpg_cifra "$out.parziale"
	st=("${PIPESTATUS[@]}")
	if ((st[0] <= 1 && st[1] == 0)); then
		mv -f -- "$out.parziale" "$out"
		rm -rf -- "$BK/dati/segreti" "$BK/archivi/segreti.tar" "$BK/archivi/segreti.tar.zst"
		printf '%s\n' "${RADICI[@]}" >"$BK/stato/segreti.radici"
		scrivi_voci_stato segreti
		date '+%F %T' >"$BK/stato/segreti.ok"
		fatto "chiavi e password (cifrate): ${RADICI[*]}"
	else
		rm -f -- "$out.parziale"
		avviso "chiavi e password non salvate (errore di tar o gpg)"
	fi
}

esporta_rete() {
	local stage percorsi=() v n mac nome tipo svc st
	titolo "${CAT_NOME[rete]}"
	if [[ $P_SEGRETI == salta || -z $P_SEGRETI ]]; then
		log "  esclusi da questa copia (resta valida la copia precedente)"
		return 0
	fi
	sel rete wifi && percorsi+=(etc/NetworkManager/system-connections)
	sel rete bluetooth && percorsi+=(var/lib/bluetooth)
	sel rete sshhost && percorsi+=('etc/ssh/ssh_host_*')
	sel rete tailscale && percorsi+=(var/lib/tailscale/tailscaled.state)
	sel rete stampanti && percorsi+=(etc/cups/printers.conf etc/cups/ppd)
	sel rete iwd && percorsi+=(var/lib/iwd)
	if [[ -s $BK/elenchi/etc-non-leggibili.txt ]]; then
		while IFS= read -r v; do percorsi+=("$(q "${v#/}")"); done <"$BK/elenchi/etc-non-leggibili.txt"
	fi
	((${#percorsi[@]})) || { log "  niente da copiare"; return 0; }
	stage=$(mktemp -d "$TMPD/rete.XXXXXX")
	root_accoda_sh "lettura di connessioni, Bluetooth e file di sistema" \
		"cd / && tar -cf $(q "$stage/rete.tar") --ignore-failed-read ${percorsi[*]} && chown $(q "$UTENTE") $(q "$stage/rete.tar")"
	root_esegui "Lettura dei dati di sistema"
	if [[ ! -s $stage/rete.tar ]]; then
		avviso "dati di rete e di sistema non salvati"
		return 1
	fi
	if [[ $P_SEGRETI == cifrati ]]; then
		gpg_cifra "$BK/rete.tar.gpg.parziale" <"$stage/rete.tar" && mv -f -- "$BK/rete.tar.gpg.parziale" "$BK/rete.tar.gpg" && rm -f -- "$BK/rete.tar"
		st=$?
	else
		(umask 077 && cp -f -- "$stage/rete.tar" "$BK/rete.tar") && rm -f -- "$BK/rete.tar.gpg"
		st=$?
	fi
	rm -f -- "$stage/rete.tar"
	((st == 0)) || { avviso "dati di rete non salvati"; return 1; }
	{
		for v in wifi bluetooth sshhost tailscale stampanti iwd; do sel rete "$v" && printf 'voce\t%s\n' "$v"; done
		if command -v nmcli >/dev/null; then
			while IFS=: read -r tipo nome; do
				[[ $tipo == vpn ]] || continue
				svc=$(nmcli -g vpn.service-type connection show "$nome" 2>/dev/null)
				[[ -n $svc ]] && printf 'vpn\t%s\n' "${svc##*.}"
			done < <(nmcli -t -f TYPE,NAME connection show 2>/dev/null)
		fi
		if command -v bluetoothctl >/dev/null; then
			mac=$(timeout 5 bluetoothctl list 2>/dev/null | awk '/^Controller/ { print $2; exit }')
			n=$(timeout 5 bluetoothctl devices Paired 2>/dev/null | grep -c '^Device')
			printf 'bluetooth\t%s\t%s\n' "${mac:--}" "${n:-0}"
		fi
	} | sort -u >"$BK/stato/rete.voci"
	date '+%F %T' >"$BK/stato/rete.ok"
	fatto "dati di rete e di sistema ($P_SEGRETI)"
}

esporta_container() {
	local m id nome img root tag v
	titolo "${CAT_NOME[container]}"
	m=$(gestore_container) || { log "  nessun gestore di container"; return 0; }
	mkdir -p "$BK/container"
	while IFS= read -r id; do
		case $id in
		img:*)
			nome=${id#img:}
			tag=$(tag_container "$nome")
			log "  esporto il container $nome..."
			if "$m" container commit "$nome" "$tag" >>"$LOG" 2>&1 &&
				"$m" save -o "$BK/container/$nome.tar.parziale" "$tag" >>"$LOG" 2>&1; then
				mv -f -- "$BK/container/$nome.tar.parziale" "$BK/container/$nome.tar"
				fatto "container $nome"
			else
				rm -f -- "$BK/container/$nome.tar.parziale"
				avviso "container $nome non esportato"
			fi
			"$m" rmi "$tag" >/dev/null 2>&1
			;;
		vol:*)
			v=${id#vol:}
			mkdir -p "$BK/container/volumi"
			if podman volume export "$v" -o "$BK/container/volumi/$v.tar.parziale" >>"$LOG" 2>&1; then
				mv -f -- "$BK/container/volumi/$v.tar.parziale" "$BK/container/volumi/$v.tar"
				fatto "volume $v"
			else
				rm -f -- "$BK/container/volumi/$v.tar.parziale"
				avviso "volume $v non esportato"
			fi
			;;
		esac
	done < <(voci_di container)
	scrivi_voci_stato container
	date '+%F %T' >"$BK/stato/container.ok"
}

# Alias, strumenti e impostazioni attive in una shell interattiva.
istantanea_shell() {
	local out
	# setsid: senza terminale di controllo bash -i non prova a prendersi il terminale.
	out=$(timeout 20 setsid bash -ic 'printf "\n@@INIZIO@@\n"; alias -p
		[[ -n ${STARSHIP_SHELL:-} ]] && echo "@@S starship"
		[[ -n ${ATUIN_SESSION:-} ]] && echo "@@S atuin"
		declare -F __zoxide_z >/dev/null && echo "@@S zoxide"
		declare -F _direnv_hook >/dev/null && echo "@@S direnv"
		{ declare -F __fzf_select__ || declare -F __fzf_history__; } >/dev/null && echo "@@S fzf"
		true' </dev/null 2>/dev/null)
	[[ $out == *@@INIZIO@@* ]] || return 0
	printf '%s\n' "${out#*@@INIZIO@@$'\n'}"
}

file_etc_personali() { # stampa "percorso<TAB>nuovo|modificato"
	local d f rel stato
	for d in "${DIR_ETC_PERSONALI[@]}"; do
		[[ -d $d ]] || continue
		while IFS= read -r -d '' f; do
			rel=${f#/etc/}
			if ((ATOMICO)) && [[ -d /usr/etc ]]; then
				if [[ -e /usr/etc/$rel ]]; then
					cmp -s -- "$f" "/usr/etc/$rel" 2>/dev/null && continue
					stato=modificato
				else
					stato=nuovo
				fi
			else
				proprietario_pacchetto "$f" && continue
				stato=nuovo
			fi
			printf '%s\t%s\n' "$f" "$stato"
		done < <(if [[ $d == /etc/systemd/system || $d == /etc/systemd/user ]]; then
			find "$d" -maxdepth 2 -type f \( -name '*.service' -o -name '*.timer' -o -name '*.socket' -o -name '*.mount' -o -name '*.path' -o -name '*.target' -o -path '*.d/*.conf' \) -print0 2>/dev/null
		else
			find "$d" -maxdepth 1 -type f -print0 2>/dev/null
		fi)
	done
}

esporta_elenchi() {
	local E=$BK/elenchi c u n i r f v k
	titolo "Elenco di app, pacchetti e impostazioni di sistema"
	rm -rf -- "$E"
	mkdir -p "$E"
	{
		printf 'Data: %s\nHost: %s\nUtente: %s (uid %s)\nSistema: %s\nDesktop: %s %s\nKernel: %s\n' \
			"$(date)" "$HOST" "$UTENTE" "$UID" "$DISTRO_NOME" "${DESKTOP:-}" "$(versione_desktop)" "$(uname -r)"
		echo
		command -v lspci >/dev/null && lspci | grep -Ei 'vga|3d|display'
		lscpu 2>/dev/null | grep -E '^(Model name|Nome modello)'
	} >"$E/sistema.txt" 2>/dev/null

	if command -v flatpak >/dev/null; then
		flatpak list --app --columns=application,origin,installation,branch,name >"$E/flatpak-app.tsv" 2>>"$LOG"
		flatpak remotes --columns=name,url,options >"$E/flatpak-remote.tsv" 2>>"$LOG"
		for i in system user; do
			flatpak pin --"$i" 2>/dev/null | awk -v i="$i" '$1 ~ /^runtime\// && $1 !~ /\.GL(32)?\.(nvidia|default)/ { print $1 "\t" i }'
		done >"$E/flatpak-runtime.tsv"
		u=${XDG_DATA_HOME:-$HOME/.local/share}/flatpak/overrides
		[[ -d $u ]] && cp -R -- "$u" "$E/flatpak-override-utente"
		[[ -d /var/lib/flatpak/overrides ]] && cp -R -- /var/lib/flatpak/overrides "$E/flatpak-override-sistema" 2>/dev/null
		log "  Flatpak: $(wc -l <"$E/flatpak-app.tsv") app, $(wc -l <"$E/flatpak-runtime.tsv") estensioni scelte da te"
	fi
	if command -v snap >/dev/null; then
		snap list 2>/dev/null | awk 'NR > 1 && $NF !~ /base|core|snapd/ && $1 !~ /^(core|snapd|bare|gnome-|gtk-common|kde-frameworks|mesa-)/ { print $1 "\t" ($NF ~ /classic/ ? "classic" : "") }' >"$E/snap.tsv"
	fi
	if command -v nix >/dev/null; then
		nix profile list >"$E/nix.txt" 2>/dev/null
	fi
	if command -v brew >/dev/null; then
		if brew bundle dump --force --file="$E/Brewfile" >>"$LOG" 2>&1; then
			log "  Homebrew: $(grep -c '^brew ' "$E/Brewfile") pacchetti"
		else
			avviso "elenco Homebrew non salvato"
		fi
	fi

	case $PKG in
	rpm-ostree)
		rpm-ostree status --json --booted 2>>"$LOG" | python3 -c '
import json, sys
d = json.load(sys.stdin)["deployments"][0]
for p in d.get("requested-packages") or []:
    print(p)
' >"$E/pacchetti.txt" 2>>"$LOG"
		rpm-ostree status --booted >"$E/rpm-ostree-stato.txt" 2>&1
		;;
	dnf) "$(dnf_cmd)" repoquery --userinstalled --qf '%{name}\n' 2>>"$LOG" | grep -v '^$' | sort -u >"$E/pacchetti.txt" ;;
	pacman)
		pacman -Qqen >"$E/pacchetti.txt" 2>>"$LOG"
		pacman -Qqem >"$E/pacchetti-aur.txt" 2>>"$LOG"
		;;
	apt) apt-mark showmanual >"$E/pacchetti.txt" 2>>"$LOG" ;;
	zypper)
		zypper --quiet --no-refresh packages --userinstalled 2>>"$LOG" |
			awk -F'|' 'NR > 2 { gsub(/ /, "", $3); if ($3 != "") print $3 }' | sort -u >"$E/pacchetti.txt"
		;;
	esac
	while read -r c _; do
		[[ -n $c ]] && command -v "$c" >/dev/null && printf '%s\n' "$c"
	done <<<"$TABELLA_STRUMENTI" >"$E/strumenti.txt"

	elenca_container >"$E/distrobox.tsv"
	if [[ -s $E/distrobox.tsv ]]; then
		while IFS=$'\t' read -r n i r; do
			printf '[%s]\nimage=%s\n' "$n" "$i"
			[[ $r == 1 ]] && printf 'root=true\n'
			printf '\n'
		done <"$E/distrobox.tsv" >"$E/distrobox.ini"
	fi

	# Shell: file predefiniti della distribuzione e istantanea della shell.
	[[ -d /etc/skel ]] && cp -R -- /etc/skel "$E/skel" 2>/dev/null
	istantanea_shell >"$E/shell.txt"

	# Strumenti per sviluppatori installati per utente.
	command -v pipx >/dev/null && pipx list --short >"$E/pipx.txt" 2>/dev/null
	command -v uv >/dev/null && uv tool list 2>/dev/null | awk '!/^-/ && NF { print $1 }' >"$E/uv-tool.txt"
	python3 -m pip list --user --format=freeze >"$E/pip-utente.txt" 2>/dev/null
	command -v npm >/dev/null && npm ls -g --depth=0 2>/dev/null | awk 'NR > 1 && $2 !~ /^\(/ { print $2 }' >"$E/npm-globali.txt"
	command -v cargo >/dev/null && cargo install --list 2>/dev/null | awk '/^[^ ]/ { print $1 }' >"$E/cargo.txt"

	# Servizi, gruppi, dischi, impostazioni di sistema.
	systemctl --user list-unit-files --state=enabled --no-legend --no-pager 2>/dev/null |
		awk '{ print $1 }' >"$E/systemd-utente.txt"
	systemctl list-unit-files --state=enabled --type=service,socket,timer,path --no-legend --no-pager 2>/dev/null |
		awk '{ print $1 }' >"$E/systemd-sistema.txt"
	crontab -l >"$E/crontab.txt" 2>/dev/null || rm -f -- "$E/crontab.txt"
	id -nG | tr ' ' '\n' >"$E/gruppi.txt"
	cp /etc/fstab "$E/fstab.txt" 2>/dev/null
	cp /etc/hosts "$E/hosts.txt" 2>/dev/null
	[[ -f /etc/environment ]] && cp /etc/environment "$E/environment.txt" 2>/dev/null
	awk '
		/^[[:space:]]*(#|$)/ { next }
		$3 == "swap" || $2 == "none" || $2 == "swap" { next }
		$2 ~ /^\/(boot|efi|boot\/efi|home|var|usr|tmp|root|srv|opt|sysroot|etc|nix|\.snapshots|var\/(home|log|cache|tmp|lib(\/.*)?))?$/ { next }
		{ print }
	' /etc/fstab >"$E/dischi.fstab" 2>/dev/null
	tr ' ' '\n' </proc/cmdline >"$E/cmdline.txt"
	{
		printf 'HOSTNAME\t%s\n' "$(hostnamectl hostname 2>/dev/null || uname -n)"
		printf 'FUSO\t%s\n' "$(timedatectl show -p Timezone --value 2>/dev/null)"
		printf 'RTC_LOCALE\t%s\n' "$(timedatectl show -p LocalRTC --value 2>/dev/null)"
		v=$(localectl status 2>/dev/null)
		printf 'LINGUA\t%s\n' "$(awk -F'LANG=' '/LANG=/ { print $2; exit }' <<<"$v")"
		printf 'TASTIERA\t%s\n' "$(awk -F': ' '/VC Keymap/ { print $2; exit }' <<<"$v")"
		printf 'TASTIERA_X11\t%s\n' "$(awk -F': ' '/X11 Layout/ { print $2; exit }' <<<"$v")"
	} >"$E/impostazioni.tsv"
	command -v lpstat >/dev/null && lpstat -v >"$E/stampanti.txt" 2>/dev/null
	if command -v firewall-cmd >/dev/null; then
		timeout 10 firewall-cmd --list-all >"$E/firewall.txt" 2>/dev/null || rm -f -- "$E/firewall.txt"
	fi
	if command -v virsh >/dev/null; then
		timeout 10 virsh -c qemu:///system list --all --name 2>/dev/null | grep . >"$E/vm-sistema.txt" || rm -f -- "$E/vm-sistema.txt"
	fi

	# File personalizzati in /etc: copia di quelli leggibili, elenco degli altri.
	: >"$E/etc-personali.tsv"
	: >"$E/etc-non-leggibili.txt"
	while IFS=$'\t' read -r f v; do
		if [[ -r $f ]]; then
			mkdir -p "$E/etc/$(dirname "${f#/}")"
			cp -p -- "$f" "$E/etc/${f#/}" 2>/dev/null
		else
			printf '%s\n' "$f" >>"$E/etc-non-leggibili.txt"
		fi
		printf '%s\t%s\n' "$f" "$v" >>"$E/etc-personali.tsv"
	done < <(file_etc_personali)
	log "  file personalizzati in /etc: $(wc -l <"$E/etc-personali.tsv")"

	# Aspetto: sfondi fuori dalla home, temi e caratteri in uso.
	mkdir -p "$E/sfondi"
	: >"$E/sfondi.tsv"
	i=0
	{
		grep -h '^Image=' "$HOME/.config/plasma-org.kde.plasma.desktop-appletsrc" "$HOME/.config/kscreenlockerrc" 2>/dev/null | cut -d= -f2-
		if command -v gsettings >/dev/null; then
			for k in "org.gnome.desktop.background picture-uri" "org.gnome.desktop.background picture-uri-dark" "org.gnome.desktop.screensaver picture-uri"; do
				# shellcheck disable=SC2086
				gsettings get $k 2>/dev/null | tr -d "'"
			done
		fi
	} | sort -u | while IFS= read -r v; do
		v=${v#file://}
		v=$(printf '%b' "${v//%/\\x}")
		v=${v%/}
		[[ -n $v && -e $v && $v != "$HOME"/* && $v != "$HOME_REALE"/* ]] || continue
		((i++))
		cp -a -- "$v" "$E/sfondi/$i-${v##*/}" 2>/dev/null && printf '%s\t%s\n' "$v" "$i-${v##*/}" >>"$E/sfondi.tsv"
	done
	if command -v dconf >/dev/null; then
		printf 'user-db:user\n' >"$TMPD/dconf-profilo"
		DCONF_PROFILE=$TMPD/dconf-profilo dconf dump / >"$E/dconf.ini" 2>/dev/null
	fi
	fatto "elenco di app, pacchetti, container e impostazioni di sistema"
}

scrivi_manifest() {
	{
		printf 'FORMATO=%q\n' "$VERSIONE_FORMATO"
		printf 'VERSIONE_PROGRAMMA=%q\n' "$VERSIONE"
		printf 'DATA=%q\n' "$(date '+%d/%m/%Y %H:%M')"
		printf 'SRC_HOST=%q\nSRC_UTENTE=%q\nSRC_UID=%q\n' "$HOST" "$UTENTE" "$UID"
		printf 'SRC_HOME=%q\nSRC_HOME_REALE=%q\n' "$HOME" "$HOME_REALE"
		printf 'SRC_ID=%q\nSRC_NOME=%q\nSRC_FAMIGLIA=%q\nSRC_PKG=%q\nSRC_ATOMICO=%q\n' "$DISTRO_ID" "$DISTRO_NOME" "$FAMIGLIA" "$PKG" "$ATOMICO"
		printf 'SRC_DESKTOP=%q\nSRC_DESKTOP_VERSIONE=%q\nSRC_SHELL=%q\n' "${DESKTOP:-}" "$(versione_desktop)" "$SHELL_LOGIN"
		printf 'SRC_PYTHON=%q\nSRC_NVIDIA=%q\nMODO=%q\n' "$PY_VERSIONE" "$(ha_nvidia && echo 1 || echo 0)" "$MODO"
	} >"$BK/manifest.env.parziale" && mv -f -- "$BK/manifest.env.parziale" "$BK/manifest.env"
}

scrivi_leggimi() {
	cat >"$BK/LEGGIMI.txt" <<EOF
Copia creata da Migrazione Linux $VERSIONE su $HOST ($DISTRO_NOME).
Ultimo aggiornamento: $(date '+%d/%m/%Y %H:%M').

Per ripristinarla sul nuovo sistema:
  1. collega questo disco;
  2. apri il file migrazione-linux.sh di questa cartella, oppure da un
     terminale aperto qui esegui:  bash migrazione-linux.sh
  3. scegli "Ripristina". L'anteprima mostra cosa succederà senza
     modificare nulla.

Contenuto:
  elenchi/    app, pacchetti, container, servizi, file personalizzati di /etc
  dati/       file copiati a specchio (dischi Linux)
  archivi/    file in archivi tar (dischi NTFS o exFAT)
  container/  immagini dei container e volumi
  programma/  PySide6 per l'interfaccia completa senza rete
  stato/      cosa contiene ogni parte e quando è stata aggiornata
  log/        registri delle copie

La copia contiene dati personali (e, se non cifrati, chiavi e password):
conserva il disco in un posto sicuro.
EOF
}

copia_programma() {
	cp -f -- "$SCRIPT" "$BK/migrazione-linux.sh" && chmod +x "$BK/migrazione-linux.sh"
	if compgen -G "$DATA_DIR/ruote/*.whl" >/dev/null; then
		mkdir -p "$BK/programma/ruote"
		cp -u -- "$DATA_DIR"/ruote/*.whl "$BK/programma/ruote/" 2>/dev/null
	fi
}

calcola_esclusione_dest() {
	local b
	DEST_ESCLUSIONE=""
	for b in "$HOME" "$HOME_REALE"; do
		case $BK in "$b"/*) DEST_ESCLUSIONE="/${BK#"$b"/}/" ;; esac
	done
}

DEST_PRONTA=""
prepara_destinazione() {
	local dest=$1 fs vid vnome vdata
	[[ -n $DEST_PRONTA && $DEST_PRONTA == "$dest" ]] && return 0
	if [[ -z $dest || ! -d $dest ]]; then
		errore "La cartella di destinazione non esiste: $dest"
		return 1
	fi
	dest=$(readlink -f -- "$dest")
	P_DEST=$dest
	BK=$dest/migrazione-linux-$HOST
	if [[ -f $BK/manifest.env ]]; then
		vid=$(source "$BK/manifest.env" >/dev/null 2>&1 && printf '%s' "$SRC_ID")
		vnome=$(source "$BK/manifest.env" >/dev/null 2>&1 && printf '%s' "$SRC_NOME")
		vdata=$(source "$BK/manifest.env" >/dev/null 2>&1 && printf '%s' "$DATA")
		if [[ $vid != "$DISTRO_ID" ]]; then
			if ((AUTO)); then
				log "In $BK c'è la copia di un altro sistema ($vnome): non la sovrascrivo."
				notifica "Copia non eseguita" "La destinazione contiene la copia di $vnome. Aprila a mano."
				return 2
			fi
			if ((PROTOCOLLO)) || ! ui_sino "In $BK c'è la copia di $vnome del $vdata, un sistema diverso da questo.

Sì: la sovrascrivo con questo sistema.
No: creo una copia separata." n; then
				BK=$dest/migrazione-linux-$HOST-$ORA
				log "La destinazione contiene la copia di $vnome: salvo questa in $BK"
			fi
		fi
	fi
	fs=$(findmnt -no FSTYPE -T "$dest" 2>/dev/null)
	MODO=$(modo_per_fs "$fs")
	if [[ $MODO == fat ]]; then
		errore "Il disco $dest è formattato FAT32 e non può contenere file oltre i 4 GB. Usa un disco ext4, btrfs, NTFS o exFAT."
		return 1
	fi
	[[ ${MIGR_MODO:-} == archivio ]] && MODO=archivio
	FS_DEST=$fs
	DEST_PRONTA=$P_DEST
	return 0
}

esegui_esportazione() {
	local c n tot=0 libero riepilogo="" testo
	prepara_destinazione "$P_DEST" || return $(($? == 2 ? 0 : 1))
	if cat_sel segreti || cat_sel rete; then
		if [[ -z $P_SEGRETI ]]; then
			if ((AUTO)); then P_SEGRETI=$S_SEGRETI_AUTO; else chiedi_protezione || return 1; fi
		fi
		[[ $P_SEGRETI == cifrati ]] && { [[ -n $PASSWORD ]] || PASSWORD=${MIGR_PASSWORD:-}; }
		if [[ $P_SEGRETI == cifrati && -z $PASSWORD ]]; then
			errore "Manca la password per cifrare chiavi e password."
			return 1
		fi
	fi
	prepara_root
	mkdir -p "$BK" 2>/dev/null || { errore "Non posso scrivere in $P_DEST."; return 1; }
	calcola_esclusione_dest
	titolo "Calcolo dello spazio necessario"
	for c in "${ORDINE_ESPORTA[@]}"; do
		cat_sel "$c" || continue
		case $c in
		segreti)
			[[ $P_SEGRETI == salta ]] && continue
			prepara_categoria segreti
			n=$(cd "$HOME" && dimensione "${RADICI[@]}")
			;;
		rete) n=0 ;;
		container)
			riepilogo+="  $(nome_breve container): non stimabile in anticipo"$'\n'
			continue
			;;
		*) n=$(stima_categoria "$c") ;;
		esac
		n=${n:-0}
		tot=$((tot + n))
		riepilogo+="  $(nome_breve "$c"): $(umano "$n")"$'\n'
	done
	libero=$(df -B1 --output=avail -- "$P_DEST" 2>/dev/null | tail -n 1 | tr -d ' ')
	libero=${libero:-0}
	if [[ $MODO == specchio ]]; then
		testo="Copia a specchio: le volte successive copia solo le differenze."
	else
		testo="Il disco è $FS_DEST: salvo i file in archivi tar per conservare permessi e collegamenti."
	fi
	testo="Destinazione: $BK
$testo

Da scrivere ora: $(umano "$tot")    Spazio libero: $(umano "$libero")
$riepilogo"
	log "$testo"
	proto "SPAZIO $tot $libero"
	if ((tot > libero)); then
		errore "Spazio insufficiente: servono $(umano "$tot"), liberi $(umano "$libero"). Libera spazio, scegli un altro disco o togli qualcosa (per esempio giochi o cartelle grandi)."
		return 1
	fi
	if ((!AUTO && !SI)); then
		ui_sino "$testo
Avvio la copia?" s || return 1
	fi

	chmod 700 "$BK" 2>/dev/null
	mkdir -p "$BK/elenchi" "$BK/stato" "$BK/log"
	esporta_elenchi
	cat_sel rete && esporta_rete
	cat_sel config && copia_categoria config
	cat_sel flatpak && copia_categoria flatpak
	cat_sel segreti && esporta_segreti
	cat_sel giochi && copia_categoria giochi
	cat_sel steamgiochi && copia_categoria steamgiochi
	cat_sel cartelle && copia_categoria cartelle
	cat_sel container && esporta_container
	titolo "Programma e riepilogo"
	scrivi_manifest
	scrivi_leggimi
	copia_programma
	((AUTO)) || salva_scelte
	date '+%d/%m/%Y %H:%M' >"$STATE_DIR/ultima-copia"
	manuale "Per ripristinare sul nuovo sistema apri $BK/migrazione-linux.sh e scegli Ripristina."
	manuale "La copia contiene dati personali e anche token salvati dai programmi: conserva il disco in un posto sicuro."
	cp -f -- "$LOG" "$BK/log/" 2>/dev/null
	resoconto esportazione
}

# ------------------------------------------------------------- copia aperta per il ripristino

trova_copia() {
	local d=$1 trovate=() voci=() x
	if [[ -f $d/manifest.env ]]; then
		printf '%s\n' "$d"
		return 0
	fi
	trovate=("$d"/migrazione-linux-*/manifest.env)
	((${#trovate[@]})) || return 1
	if ((${#trovate[@]} == 1)); then
		dirname "${trovate[0]}"
		return 0
	fi
	for x in "${trovate[@]}"; do
		x=${x%/manifest.env}
		voci+=("$x" "${x##*/}")
	done
	ui_menu "Ho trovato più copie: quale ripristino?" "${voci[@]}"
}

apri_copia() {
	BK=$(trova_copia "$1") || { errore "In $1 non c'è una copia di Migrazione Linux."; return 1; }
	SRC_ATOMICO=0 SRC_DESKTOP_VERSIONE="" SRC_PYTHON="" SRC_NVIDIA=0
	# shellcheck source=/dev/null
	source "$BK/manifest.env" || { errore "Il file manifest.env della copia è illeggibile."; return 1; }
	if ((${FORMATO:-0} > VERSIONE_FORMATO)); then
		errore "Questa copia è stata creata da una versione più recente del programma: usa il migrazione-linux.sh che si trova nella copia."
		return 1
	fi
	CROSS=0
	[[ $SRC_ID != "$DISTRO_ID" ]] && CROSS=1
	calcola_prefissi
	return 0
}

copie_trovate() { # cerca copie nei dischi montati
	local d f
	for d in /run/media/"$UTENTE"/* /media/"$UTENTE"/* /media/* /var/mnt/* /mnt/* "$HOME"; do
		for f in "$d"/migrazione-linux-*/manifest.env "$d"/*/migrazione-linux-*/manifest.env; do
			(
				source "$f" >/dev/null 2>&1 || exit 0
				rec K "${f%/manifest.env}" "$SRC_HOST" "$SRC_NOME" "$DATA" "$([[ -f ${f%/manifest.env}/segreti.tar.gpg || -f ${f%/manifest.env}/rete.tar.gpg ]] && echo 1 || echo 0)"
			)
		done
	done | sort -u
}

calcola_prefissi() {
	local p
	VECCHI_PREFISSI=()
	for p in "$SRC_HOME_REALE" "$SRC_HOME"; do
		[[ -n $p && $p != "$HOME" && $p != "$HOME_REALE" ]] || continue
		in_lista "$p" "${VECCHI_PREFISSI[@]}" && continue
		VECCHI_PREFISSI+=("$p")
	done
	if ((${#VECCHI_PREFISSI[@]} == 2 && ${#VECCHI_PREFISSI[1]} > ${#VECCHI_PREFISSI[0]})); then
		VECCHI_PREFISSI=("${VECCHI_PREFISSI[1]}" "${VECCHI_PREFISSI[0]}")
	fi
}

categoria_presente() {
	[[ -f $BK/stato/$1.ok ]]
}

archivio_di() {
	local f
	for f in "$BK/archivi/$1.tar.zst" "$BK/archivi/$1.tar"; do
		[[ -f $f ]] && { printf '%s\n' "$f"; return 0; }
	done
	return 1
}

# Estrae dalla copia un singolo file delle impostazioni (anche dagli archivi).
file_dalla_copia() { # categoria percorso destinazione
	local ar dec=()
	if [[ -f $BK/dati/$1/$2 ]]; then
		cp -p -- "$BK/dati/$1/$2" "$3"
	elif ar=$(archivio_di "$1"); then
		[[ $ar == *.zst ]] && dec=(-I zstd)
		tar "${dec[@]}" -xOf "$ar" -- "$2" >"$3" 2>/dev/null && [[ -s $3 ]]
	else
		return 1
	fi
}

# ------------------------------------------------------------- inventario per il ripristino

voce_stato() { # categoria → righe id<TAB>etichetta<TAB>byte (dalla copia)
	local c=$1 r
	if [[ -s $BK/stato/$c.voci ]]; then
		cat "$BK/stato/$c.voci"
	elif [[ -s $BK/stato/$c.radici ]]; then
		while IFS= read -r r; do printf '%s\t%s\t0\n' "$r" "$r"; done <"$BK/stato/$c.radici"
	fi
}

dim_copia() { # categoria radice
	if [[ -e $BK/dati/$1/$2 ]]; then
		du -sb -- "$BK/dati/$1/$2" 2>/dev/null | awk '{ print $1 }'
	else
		echo 0
	fi
}

calcola_pacchetti_rip() { # stampa nome<TAB>origine<TAB>tipo(repo|aur|assente)
	local E=$BK/elenchi n m p v svc
	local -A orig=()
	local candidati=()
	if [[ -s $E/pacchetti.txt ]]; then
		while IFS= read -r n; do
			[[ -n $n ]] || continue
			m=$(mappa_pacchetto "$SRC_FAMIGLIA" "$FAMIGLIA" "$n")
			[[ -z $m || $m == - || -n ${orig[$m]:-} ]] && continue
			orig[$m]="pacchetto $n"
			candidati+=("$m")
		done <"$E/pacchetti.txt"
	fi
	if [[ $SRC_PKG == pacman && $PKG == pacman && -s $E/pacchetti-aur.txt ]]; then
		while IFS= read -r n; do
			[[ -n $n && -z ${orig[aur:$n]:-} ]] || continue
			orig[aur:$n]="AUR"
			candidati+=("aur:$n")
		done <"$E/pacchetti-aur.txt"
	fi
	if [[ -s $E/strumenti.txt ]]; then
		while IFS= read -r n; do
			[[ -n $n ]] || continue
			command -v "$n" >/dev/null && continue
			m=$(pacchetto_strumento "$n" "$FAMIGLIA")
			[[ -z $m || $m == - || -n ${orig[$m]:-} ]] && continue
			orig[$m]="comando $n"
			candidati+=("$m")
		done <"$E/strumenti.txt"
	fi
	if [[ -s $BK/stato/rete.voci ]]; then
		while IFS=$'\t' read -r v svc; do
			[[ $v == vpn ]] || continue
			m=$(mappa_pacchetto fedora "$FAMIGLIA" "NetworkManager-$svc")
			[[ -n ${orig[$m]:-} ]] && continue
			orig[$m]="VPN $svc"
			candidati+=("$m")
		done <"$BK/stato/rete.voci"
	fi
	for m in "${candidati[@]}"; do
		if [[ $m == aur:* ]]; then
			p=${m#aur:}
			pkg_installato "$p" && continue
			if aur_disponibile "$p"; then rec "aur:$p" "${orig[$m]}" aur; else rec "$p" "${orig[$m]}" assente; fi
			continue
		fi
		pkg_installato "$m" && continue
		if pkg_disponibile "$m"; then
			rec "$m" "${orig[$m]}" repo
		elif [[ $PKG == pacman ]] && aur_disponibile "$m"; then
			rec "aur:$m" "${orig[$m]}" aur
		else
			rec "$m" "${orig[$m]}" assente
		fi
	done
}

inv_rip_programmi() {
	local nome orig tipo pred=1 nota="" s classic
	rec C programmi "${CAT_NOME[programmi]}" 1 "${CAT_DESC[programmi]}"
	if ((ATOMICO)); then
		pred=0
		nota="Su un sistema atomico conviene installare solo il necessario: ogni pacchetto si aggiunge all'immagine del sistema."
	fi
	while IFS=$'\t' read -r nome orig tipo; do
		case $tipo in
		repo) rec V programmi "$nome" "$nome" "" "$pred" "Dal vecchio sistema: $orig. $nota" ;;
		aur) rec V programmi "$nome" "${nome#aur:} (AUR)" "" "$pred" "Dal vecchio sistema: $orig. Viene compilato da AUR con $AUR." ;;
		assente) rec V programmi "assente:$nome" "$nome: non disponibile qui" "" -1 "Dal vecchio sistema: $orig. Cerca un equivalente, oppure usa Flatpak, Homebrew o un container." ;;
		esac
	done < <(calcola_pacchetti_rip)
	if [[ -s $BK/elenchi/snap.tsv ]]; then
		while IFS=$'\t' read -r s classic; do
			[[ -n $s ]] || continue
			if command -v snap >/dev/null; then
				rec V programmi "snap:$s" "$s (Snap)" "" 1 "$classic"
			else
				rec V programmi "snapinfo:$s" "$s: era uno Snap" "" -1 "Qui Snap non c'è: cerca la versione Flatpak su Flathub."
			fi
		done <"$BK/elenchi/snap.tsv"
	fi
}

inv_rip_flatpakapp() {
	local id origin inst branch nome lab ref
	[[ -s $BK/elenchi/flatpak-app.tsv ]] || return 0
	rec C flatpakapp "${CAT_NOME[flatpakapp]}" 1 "${CAT_DESC[flatpakapp]}"
	while IFS=$'\t' read -r id origin inst branch nome; do
		[[ -n $id ]] || continue
		command -v flatpak >/dev/null && flatpak info --"$inst" "$id" >/dev/null 2>&1 && continue
		lab=${nome:-$id}
		[[ $inst == user ]] && lab+=" (solo per il tuo utente)"
		rec V flatpakapp "$id" "$lab" "" 1 "$id da $origin"
	done <"$BK/elenchi/flatpak-app.tsv"
	if [[ -s $BK/elenchi/flatpak-runtime.tsv ]]; then
		while IFS=$'\t' read -r ref inst; do
			[[ -n $ref ]] || continue
			command -v flatpak >/dev/null && flatpak info --"$inst" "$ref" >/dev/null 2>&1 && continue
			id=${ref#runtime/}
			rec V flatpakapp "rt:$ref" "Estensione ${id%%/*}" "" 1 "Installata a mano sul vecchio sistema (temi, plugin, livelli Vulkan)."
		done <"$BK/elenchi/flatpak-runtime.tsv"
	fi
}

inv_rip_config() {
	local r n
	categoria_presente config || return 0
	rec C config "${CAT_NOME[config]}" 1 "${CAT_DESC[config]}"
	n=$(($(dim_copia config .config) + $(dim_copia config .local)))
	rec V config _base "Impostazioni del desktop e dei programmi (~/.config, ~/.local)" "$n" 1 "Al termine conviene riavviare: alcune impostazioni del desktop si applicano al nuovo accesso."
	while IFS= read -r r; do
		[[ -n $r && $r != .config && $r != .local ]] || continue
		rec V config "$r" "~/$r" "$(dim_copia config "$r")" 1 ""
	done <"$BK/stato/config.radici"
}

file_shell=(.bashrc .bash_profile .profile .zshrc .config/fish/config.fish)

righe_aggiunte() { # skel_vecchio file_vecchio [nuovo_predefinito]: righe personali
	if [[ -f $1 ]]; then
		diff --changed-group-format='%>' --unchanged-group-format='' -- "$1" "$2"
	elif [[ -f ${3:-} ]]; then
		diff --changed-group-format='%>' --unchanged-group-format='' -- "$3" "$2"
	else
		cat -- "$2"
	fi
}

inv_rip_shell() {
	local f vecchio n alias_vecchi alias_nuovi riga nome valore s strum_vecchi strum_nuovi utente p ok
	local t=$TMPD/shell-inv
	mkdir -p "$t"
	rec C shell "${CAT_NOME[shell]}" 1 "${CAT_DESC[shell]}"
	if categoria_presente config && ((CROSS)); then
		for f in "${file_shell[@]}"; do
			[[ -f $HOME/$f ]] || continue
			vecchio=$t/${f//\//_}
			file_dalla_copia config "$f" "$vecchio" || continue
			cmp -s "$vecchio" "$HOME/$f" && continue
			n=$(righe_aggiunte "$BK/elenchi/skel/$f" "$vecchio" "$HOME/$f" | grep -cv '^[[:space:]]*$')
			rec V shell "unisci:$f" "~/$f: tieni quello di questo sistema e aggiungi le tue $n righe" "" 1 "Senza questa voce il file viene sostituito con quello del vecchio sistema."
		done
	fi
	# Alias e strumenti che il vecchio sistema attivava da solo, fuori dai tuoi file.
	[[ -s $BK/elenchi/shell.txt ]] || return 0
	utente=""
	for f in .bashrc .bash_aliases .bash_profile .profile; do
		file_dalla_copia config "$f" "$t/u" 2>/dev/null && utente+=$(<"$t/u")$'\n'
	done
	alias_nuovi=$(istantanea_shell)
	alias_vecchi=$(grep '^alias ' "$BK/elenchi/shell.txt")
	while IFS= read -r riga; do
		[[ $riga =~ ^alias\ ([^=]+)=(.*)$ ]] || continue
		nome=${BASH_REMATCH[1]}
		valore=${BASH_REMATCH[2]}
		grep -qE "alias[[:space:]]+$(sed_re "$nome")=" <<<"$utente" && continue
		in_righe "$riga" "$alias_nuovi" && continue
		ok=1
		while read -r p; do [[ -e $p ]] || ok=0; done < <(grep -oE '/[A-Za-z0-9._/-]+' <<<"$valore")
		p=${valore#\'}
		p=${p%\'}
		p=${p//\'\\\'\'/\'}
		p=${p%% *}
		[[ -n $p && $p != /* ]] && ! command -v "$p" >/dev/null && ok=0
		((ok)) || continue
		rec V shell "alias:$nome" "Alias $nome che il vecchio sistema ti dava di serie" "" 1 "$riga"
	done <<<"$alias_vecchi"
	strum_vecchi=$(sed -n 's/^@@S //p' "$BK/elenchi/shell.txt")
	strum_nuovi=$(sed -n 's/^@@S //p' <<<"$alias_nuovi")
	for s in $strum_vecchi; do
		in_righe "$s" "$strum_nuovi" && continue
		grep -qE "$s (init|hook)|$s --bash" <<<"$utente" && continue
		rec V shell "avvio:$s" "Attiva $s nel terminale, come sul vecchio sistema" "" 1 "Era attivato dalla distribuzione, non dai tuoi file."
	done
}

inv_rip_semplice() { # categoria con voci elencate in stato/<c>.voci o .radici
	local c=$1 id lab n nota=${2:-}
	categoria_presente "$c" || return 0
	rec C "$c" "${CAT_NOME[$c]}" 1 "${CAT_DESC[$c]}"
	while IFS=$'\t' read -r id lab n; do
		[[ -n $id ]] || continue
		[[ ${n:-0} =~ ^(0|-)$ ]] && n=$(dim_copia "$c" "$id")
		rec V "$c" "$id" "${lab:-$id}" "$n" 1 "$nota"
	done < <(voce_stato "$c")
}

inv_rip_rete() {
	local v a b lab mac_qui
	[[ -s $BK/stato/rete.voci ]] || return 0
	rec C rete "${CAT_NOME[rete]}" 1 "${CAT_DESC[rete]}"
	mac_qui=$(timeout 5 bluetoothctl list 2>/dev/null | awk '/^Controller/ { print $2; exit }')
	while IFS=$'\t' read -r v a b; do
		[[ $v == voce ]] || continue
		case $a in
		wifi) rec V rete wifi "Connessioni di rete (Wi-Fi, VPN, cablate)" "" 1 "Le connessioni con lo stesso nome già presenti qui non vengono toccate." ;;
		bluetooth)
			lab=$(awk -F'\t' '$1 == "bluetooth" { print $2 }' "$BK/stato/rete.voci")
			if [[ -n $lab && $lab != - && -n $mac_qui && ${lab^^} == "${mac_qui^^}" ]]; then
				rec V rete bluetooth "Dispositivi Bluetooth associati" "" 1 "Stesso adattatore Bluetooth: i dispositivi restano associati."
			else
				rec V rete bluetoothinfo "Dispositivi Bluetooth: vanno riassociati" "" -1 "L'adattatore Bluetooth è diverso (o spento): gli abbinamenti non si possono trasferire."
			fi
			;;
		sshhost) rec V rete sshhost "Identità SSH del computer" "" 1 "Le chiavi del server SSH tornano quelle di prima." ;;
		tailscale) rec V rete tailscale "Identità Tailscale del computer" "" 1 "Serve tailscale installato: il computer torna con lo stesso nome e indirizzo." ;;
		stampanti) rec V rete stampanti "Stampanti" "" 1 "Serve CUPS installato." ;;
		iwd) rec V rete iwd "Reti Wi-Fi di iwd" "" 1 "Solo se qui usi iwd senza NetworkManager." ;;
		esac
	done <"$BK/stato/rete.voci"
}

inv_rip_brew() {
	local tipo nome
	[[ -s $BK/elenchi/Brewfile ]] || return 0
	grep -qE '^(brew|cask) ' "$BK/elenchi/Brewfile" || return 0
	rec C brew "${CAT_NOME[brew]}" 1 "${CAT_DESC[brew]}"
	while read -r tipo nome _; do
		nome=${nome//\"/}
		nome=${nome%,}
		case $tipo in
		brew | cask)
			command -v brew >/dev/null && brew list --versions "$nome" >/dev/null 2>&1 && continue
			rec V brew "$tipo:$nome" "$nome$([[ $tipo == cask ]] && echo ' (cask)')" "" 1 ""
			;;
		esac
	done <"$BK/elenchi/Brewfile"
}

inv_rip_strumenti() {
	local n
	local E=$BK/elenchi
	{ [[ -s $E/pipx.txt || -s $E/uv-tool.txt || -s $E/pip-utente.txt || -s $E/npm-globali.txt || -s $E/cargo.txt ]]; } || return 0
	rec C strumenti "${CAT_NOME[strumenti]}" 1 "${CAT_DESC[strumenti]}"
	if [[ -s $E/pipx.txt ]]; then
		n=$(wc -l <"$E/pipx.txt")
		rec V strumenti pipx "Reinstalla gli strumenti pipx ($n)" "" 1 "Ricrea gli ambienti con il Python di questo sistema ($PY_VERSIONE)."
	fi
	if [[ -s $E/uv-tool.txt ]]; then
		rec V strumenti uv "Reinstalla gli strumenti uv: $(tr '\n' ' ' <"$E/uv-tool.txt")" "" "$([[ $SRC_PYTHON != "$PY_VERSIONE" ]] && echo 1 || echo 0)" "Utile se la versione di Python è cambiata ($SRC_PYTHON → $PY_VERSIONE)."
	fi
	[[ -s $E/pip-utente.txt ]] && rec V strumenti pipinfo "Pacchetti pip installati con --user: $(wc -l <"$E/pip-utente.txt")" "" -1 "Elenco in elenchi/pip-utente.txt della copia: reinstallali con pipx o in un ambiente virtuale."
	[[ -s $E/npm-globali.txt ]] && rec V strumenti npminfo "Pacchetti npm globali: $(tr '\n' ' ' <"$E/npm-globali.txt")" "" -1 "Se usavi nvm tornano con le impostazioni, altrimenti reinstallali con npm -g."
	[[ -s $E/cargo.txt ]] && rec V strumenti cargoinfo "Programmi installati con cargo: $(tr '\n' ' ' <"$E/cargo.txt")" "" -1 "Tornano con ~/.cargo; se non partono, reinstallali con cargo install."
}

inv_rip_distrobox() {
	local nome img root lab v
	{ [[ -s $BK/elenchi/distrobox.tsv ]] || compgen -G "$BK/container/volumi/*.tar" >/dev/null; } || return 0
	rec C distrobox "${CAT_NOME[distrobox]}" 1 "${CAT_DESC[distrobox]}"
	while IFS=$'\t' read -r nome img root; do
		[[ -n $nome ]] || continue
		lab="$nome ($img"
		[[ $root == 1 ]] && lab+=", root"
		[[ -f $BK/container/$nome.tar ]] && lab+=", con i programmi installati"
		rec V distrobox "dbx:$nome" "$lab)" "" 1 ""
	done <"$BK/elenchi/distrobox.tsv"
	for v in "$BK"/container/volumi/*.tar; do
		v=${v##*/}
		v=${v%.tar}
		rec V distrobox "vol:$v" "Volume $v" "$(du -sb "$BK/container/volumi/$v.tar" 2>/dev/null | awk '{ print $1 }')" 1 ""
	done
}

inv_rip_profili() {
	local nome cmd id nat fp sn trovato
	rec C profili "${CAT_NOME[profili]}" 1 "${CAT_DESC[profili]}"
	while IFS='|' read -r nome cmd id nat fp sn; do
		trovato=0
		grep -qxF ".var/app/$id" "$BK/stato/flatpak.radici" 2>/dev/null && trovato=1
		[[ -e $BK/dati/config/$nat || (-n $sn && $sn != - && -e $BK/dati/config/$sn) ]] && trovato=1
		grep -qxF "$nat" "$BK/stato/config.radici" 2>/dev/null && trovato=1
		grep -qxF "$id" <(cut -f1 "$BK/elenchi/flatpak-app.tsv" 2>/dev/null) && trovato=1
		((trovato)) || continue
		rec V profili "$nome" "$nome: sposta il profilo se qui usi un'altra versione" "" 1 "Nativa ~/$nat, Flatpak ~/$fp$([[ $sn != - ]] && echo ", Snap ~/$sn")"
	done <<<"$TABELLA_PROFILI"
}

gruppi_mancanti() {
	local g miei
	[[ -s $BK/elenchi/gruppi.txt ]] || return 0
	miei=$(id -nG "$UTENTE" | tr ' ' '\n')
	while IFS= read -r g; do
		[[ -n $g && $g != "$UTENTE" ]] || continue
		{ getent group "$g" >/dev/null || grep -qs "^$g:" /usr/lib/group; } || continue
		in_righe "$g" "$miei" && continue
		printf '%s\n' "$g"
	done <"$BK/elenchi/gruppi.txt"
}

inv_rip_sistema() {
	local E=$BK/elenchi p spec mp tipo opz resto ok g miei manca=() vecchia attuale u f stato riga k v qui pred
	rec C sistema "${CAT_NOME[sistema]}" 1 "${CAT_DESC[sistema]}"
	for p in "${VECCHI_PREFISSI[@]}"; do
		[[ -e $p || -L $p ]] && continue
		rec V sistema "collegamento:$p" "Collegamento dal vecchio percorso della home ($p)" "" 1 "I programmi che ricordano il vecchio percorso continuano a funzionare."
	done
	if [[ -s $E/dischi.fstab ]]; then
		while read -r spec mp tipo opz resto; do
			[[ -z $spec || $spec == \#* ]] && continue
			awk -v m="$mp" '!/^[[:space:]]*#/ && $2 == m { f = 1 } END { exit !f }' /etc/fstab 2>/dev/null && continue
			ok=0
			case $spec in
			UUID=*) [[ -e /dev/disk/by-uuid/${spec#UUID=} ]] && ok=1 ;;
			LABEL=*) [[ -e /dev/disk/by-label/${spec#LABEL=} ]] && ok=1 ;;
			PARTUUID=*) [[ -e /dev/disk/by-partuuid/${spec#PARTUUID=} ]] && ok=1 ;;
			PARTLABEL=*) [[ -e /dev/disk/by-partlabel/${spec#PARTLABEL=} ]] && ok=1 ;;
			/dev/*) [[ -e $spec ]] && ok=1 ;;
			*) ok=2 ;;
			esac
			case $ok in
			1) rec V sistema "fstab:$mp" "Monta il disco dati in $mp all'avvio" "" 1 "$spec $mp $tipo $opz: stesso percorso di prima, così librerie Steam e collegamenti funzionano. Viene aggiunto nofail." ;;
			0) rec V sistema "fstabinfo:$mp" "Disco $mp: non collegato" "" -1 "Quando lo colleghi, montalo di nuovo in $mp ($spec)." ;;
			2) rec V sistema "fstabinfo:$mp" "Condivisione di rete $mp" "" -1 "$spec: riconfigurala a mano, le credenziali non vengono copiate." ;;
			esac
		done <"$E/dischi.fstab"
	fi
	if [[ -s $E/gruppi.txt ]]; then
		mapfile -t manca < <(gruppi_mancanti)
		((${#manca[@]})) && rec V sistema gruppi "Aggiungimi ai gruppi: ${manca[*]}" "" 1 "Gruppi in cui eri sul vecchio sistema (per esempio per Docker, libvirt o dispositivi)."
	fi
	vecchia=${SRC_SHELL##*/}
	attuale=${SHELL_LOGIN##*/}
	if [[ -n $vecchia && $vecchia != "$attuale" ]]; then
		rec V sistema shell "Usa $vecchia come shell di accesso (qui è $attuale)" "" 1 "Le tue impostazioni del terminale sono per $vecchia."
	fi
	if [[ -s $E/systemd-sistema.txt ]]; then
		while IFS= read -r u; do
			[[ -n $u ]] || continue
			[[ $u =~ $SERVIZI_ESCLUSI ]] && continue
			systemctl is-enabled -q "$u" 2>/dev/null && continue
			systemctl cat "$u" >/dev/null 2>&1 || continue
			rec V sistema "servizio:$u" "Attiva il servizio $u" "" 1 "Era attivo sul vecchio sistema."
		done <"$E/systemd-sistema.txt"
	fi
	if [[ -s $E/etc-personali.tsv ]]; then
		while IFS=$'\t' read -r f stato; do
			[[ -n $f ]] || continue
			if [[ ! -f $E/etc/${f#/} ]]; then
				if [[ -f $BK/rete.tar.gpg || -f $BK/rete.tar ]]; then
					rec V sistema "etcprot:$f" "$f (file protetto)" "" 0 "File $stato sul vecchio sistema, salvato con i dati di sistema."
				else
					rec V sistema "etcinfo:$f" "$f: non salvato" "" -1 "Era leggibile solo dall'amministratore: salva anche Rete e identità del computer per includerlo."
				fi
				continue
			fi
			[[ -f $f ]] && cmp -s "$f" "$E/etc/${f#/}" && continue
			case $f in
			/etc/udev/* | /etc/sysctl.d/* | /etc/modprobe.d/* | /etc/modules-load.d/* | /etc/X11/* | /etc/security/* | /etc/tmpfiles.d/* | /etc/NetworkManager/conf.d/* | /etc/fonts/*) pred=1 ;;
			*) pred=0 ;;
			esac
			[[ -e $f ]] && riga="sostituisce quello di questo sistema" || riga="file nuovo"
			rec V sistema "etc:$f" "$f ($riga)" "" "$pred" "File $stato sul vecchio sistema."
		done <"$E/etc-personali.tsv"
	fi
	if [[ -s $E/hosts.txt ]]; then
		u=$(grep -vE '^[[:space:]]*(#|$)|localhost|ip6-' "$E/hosts.txt" | grep -vxFf /etc/hosts | grep -c .)
		((u)) && rec V sistema hosts "Righe personali di /etc/hosts ($u)" "" 1 "$(grep -vE '^[[:space:]]*(#|$)|localhost|ip6-' "$E/hosts.txt" | grep -vxFf /etc/hosts | tr '\n' ';')"
	fi
	if [[ -s $E/environment.txt ]]; then
		u=$(grep -vE '^[[:space:]]*(#|$)' "$E/environment.txt" | grep -vxFf /etc/environment 2>/dev/null | grep -c .)
		((u)) && rec V sistema environment "Variabili di /etc/environment ($u)" "" 1 "$(grep -vE '^[[:space:]]*(#|$)' "$E/environment.txt" | tr '\n' ';')"
	fi
	if [[ -s $E/impostazioni.tsv ]]; then
		while IFS=$'\t' read -r k v; do
			[[ -n $v ]] || continue
			case $k in
			HOSTNAME)
				qui=$(hostnamectl hostname 2>/dev/null || uname -n)
				[[ $v != "$qui" ]] && rec V sistema "hostname:$v" "Nome del computer: $v (qui è $qui)" "" 1 "Utile per KDE Connect, Syncthing e per chi si collega a questo computer."
				;;
			FUSO)
				qui=$(timedatectl show -p Timezone --value 2>/dev/null)
				[[ $v != "$qui" ]] && rec V sistema "fuso:$v" "Fuso orario: $v (qui è $qui)" "" 1 ""
				;;
			RTC_LOCALE)
				qui=$(timedatectl show -p LocalRTC --value 2>/dev/null)
				[[ $v == yes && $qui != yes ]] && rec V sistema rtc "Orologio hardware in ora locale (dual boot con Windows)" "" 1 "Come sul vecchio sistema: evita che Windows mostri l'ora sbagliata."
				;;
			LINGUA)
				qui=$(localectl status 2>/dev/null | awk -F'LANG=' '/LANG=/ { print $2; exit }')
				if [[ $v != "$qui" ]]; then
					if grep -qix "$(sed 's/UTF-8/utf8/I' <<<"$v")" <<<"$(locale -a 2>/dev/null)"; then
						rec V sistema "lingua:$v" "Lingua del sistema: $v (qui è ${qui:-non impostata})" "" 1 ""
					else
						rec V sistema "linguainfo:$v" "Lingua $v: non installata qui" "" -1 "Installala dalle impostazioni della lingua della distribuzione."
					fi
				fi
				;;
			TASTIERA)
				qui=$(localectl status 2>/dev/null | awk -F': ' '/VC Keymap/ { print $2; exit }')
				[[ $v != "$qui" && $v != "(unset)" && $v != n/a ]] && rec V sistema "tastiera:$v" "Tastiera della console: $v (qui è ${qui:-non impostata})" "" 1 ""
				;;
			esac
		done <"$E/impostazioni.tsv"
	fi
	if { [[ -s $E/distrobox.tsv ]] || command -v podman >/dev/null; } && ! grep -qs "^$UTENTE:" /etc/subuid; then
		rec V sistema subuid "Intervalli di utenti per i container senza root" "" 1 "Servono a podman e distrobox."
	fi
	[[ -s $E/crontab.txt ]] && rec V sistema crontab "Attività pianificate (crontab)" "" 1 "$(head -c 200 "$E/crontab.txt" | tr '\n' ';')"
	if [[ -s $E/cmdline.txt ]]; then
		u=$(grep -vE '^(BOOT_IMAGE|root|rootflags|rw|ro|rhgb|quiet|splash|ostree|initrd|resume|rd\.|zswap\.|loglevel|systemd\.|nvme_load|cryptdevice|lsm)' "$E/cmdline.txt" | grep -vxFf <(tr ' ' '\n' </proc/cmdline) | tr '\n' ' ')
		[[ -n ${u// /} ]] && rec V sistema kargs "Parametri del kernel che avevi: $u" "" -1 "Aggiungili dalla configurazione del bootloader se ti servono ancora."
	fi
	[[ -s $E/firewall.txt ]] && rec V sistema firewall "Porte aperte nel firewall del vecchio sistema" "" -1 "$(grep -E '^[[:space:]]*(services|ports):' "$E/firewall.txt" | tr -s ' ' | tr '\n' ';')"
	[[ -s $E/vm-sistema.txt ]] && rec V sistema vminfo "Macchine virtuali di sistema: $(tr '\n' ' ' <"$E/vm-sistema.txt")" "" -1 "Stanno in /var/lib/libvirt: non vengono copiate. Esportale con virsh dumpxml e copia le immagini a mano."
	[[ -s $E/nix.txt ]] && rec V sistema nixinfo "Usavi Nix" "" -1 "Reinstalla Nix e ricrea il profilo (o home-manager) dalla tua configurazione."
	if [[ ${SRC_NVIDIA:-0} == 1 ]] && ha_nvidia && [[ ! -d /sys/module/nvidia ]]; then
		rec V sistema nvidiainfo "Driver NVIDIA non attivo" "" -1 "$(case $FAMIGLIA in arch) echo "Installa il driver NVIDIA (su CachyOS: CachyOS Hello o chwd)." ;; fedora) echo "Installa akmod-nvidia da RPM Fusion." ;; debian) echo "Installa il driver con ubuntu-drivers o nvidia-driver." ;; *) echo "Installa il driver NVIDIA della distribuzione." ;; esac)"
	fi
}

inv_rip_controlli() {
	rec C controlli "${CAT_NOME[controlli]}" 1 "${CAT_DESC[controlli]}"
	rec V controlli voci "Disattiva le voci di avvio e del menu che puntano a programmi assenti" "" 1 "Le voci vengono spostate in ~/.migrazione-precedenti, non cancellate."
	[[ -s $BK/elenchi/sfondi.tsv ]] && rec V controlli sfondi "Recupera gli sfondi che stavano fuori dalla home" "" 1 "Vengono copiati in ~/.local/share/wallpapers/migrazione."
	rec V controlli temi "Controlla temi, icone e caratteri mancanti" "" 1 ""
	rec V controlli percorsi "Aggiorna i percorsi del vecchio sistema nei file di configurazione" "" "$( ((${#VECCHI_PREFISSI[@]})) && echo 1 || echo -1)" "$( ((${#VECCHI_PREFISSI[@]})) && echo "${VECCHI_PREFISSI[*]} → $HOME" || echo "La home è nello stesso percorso: niente da aggiornare.")"
}

inventario_ripristino() {
	rec I sorgente "$SRC_NOME"
	rec I host "$SRC_HOST"
	rec I data "$DATA"
	rec I destinazione "$DISTRO_NOME"
	rec I cifrata "$(copia_cifrata >/dev/null && echo 1 || echo 0)"
	rec I modo "$MODO"
	rec I cross "$CROSS"
	if [[ ${SRC_DESKTOP:-} == *KDE* && ${DESKTOP:-} == *KDE* && -n ${SRC_DESKTOP_VERSIONE:-} ]]; then
		local qui
		qui=$(versione_desktop)
		if [[ -n $qui ]] && [[ $(printf '%s\n%s\n' "$qui" "$SRC_DESKTOP_VERSIONE" | sort -V | head -n 1) == "$qui" && $qui != "$SRC_DESKTOP_VERSIONE" ]]; then
			rec I avviso "Questo Plasma ($qui) è più vecchio di quello della copia ($SRC_DESKTOP_VERSIONE): alcune impostazioni potrebbero non essere lette."
		fi
	fi
	inv_rip_flatpakapp
	inv_rip_config
	inv_rip_shell
	inv_rip_semplice flatpak
	if categoria_presente segreti; then inv_rip_semplice segreti; fi
	inv_rip_rete
	inv_rip_semplice giochi
	inv_rip_semplice steamgiochi
	inv_rip_semplice cartelle
	inv_rip_brew
	inv_rip_strumenti
	inv_rip_distrobox
	inv_rip_profili
	inv_rip_sistema
	inv_rip_controlli
	inv_rip_programmi
}

# ------------------------------------------------------------- ripristino

chiudi_app_aperte() {
	local aperte=() id steam=0 i
	if cat_sel flatpak && command -v flatpak >/dev/null; then
		while read -r id; do
			[[ -n $id && $id != "${FLATPAK_ID:-}" ]] || continue
			{ sel flatpak "$id" || sel flatpak ".var/app/$id"; } && aperte+=("$id")
		done < <(flatpak ps --columns=application 2>/dev/null | sort -u)
	fi
	if { cat_sel giochi || cat_sel steamgiochi; } && pgrep -u "$UID" -x steam >/dev/null; then steam=1; fi
	((${#aperte[@]} + steam)) || return 0
	if ((PROTOCOLLO)) || ui_sino "Queste app sono aperte e vanno chiuse prima di ripristinarne i dati:
${aperte[*]}$( ((steam)) && echo ' Steam')

Le chiudo io?" s; then
		for id in "${aperte[@]}"; do run flatpak kill "$id"; done
		if ((steam)); then
			run steam -shutdown
			for i in $(seq 30); do
				pgrep -u "$UID" -x steam >/dev/null || break
				sleep 1
			done
		fi
		return 0
	fi
	ui_sino "Continuo senza chiuderle? I dati di queste app potrebbero non essere ripristinati correttamente." n
}

ferma_plasma() {
	((SIMULA)) && return 0
	[[ ${XDG_CURRENT_DESKTOP:-} == *KDE* ]] || return 0
	pgrep -u "$UID" -x plasmashell >/dev/null || return 0
	log "  chiudo il pannello di Plasma, altrimenti alla chiusura riscriverebbe la vecchia configurazione"
	if systemctl --user is-active -q plasma-plasmashell.service 2>/dev/null; then
		systemctl --user stop plasma-plasmashell.service
	elif command -v kquitapp6 >/dev/null; then
		kquitapp6 plasmashell >/dev/null 2>&1
	else
		kquitapp5 plasmashell >/dev/null 2>&1 || pkill -u "$UID" -x plasmashell
	fi
	PLASMA_FERMATO=1
	RIAVVIO_CONSIGLIATO=1
}

riavvia_plasma() {
	((PLASMA_FERMATO)) || return 0
	PLASMA_FERMATO=0
	if ! systemctl --user start plasma-plasmashell.service >/dev/null 2>&1; then
		if command -v kstart >/dev/null; then
			kstart plasmashell >/dev/null 2>&1
		else
			setsid plasmashell >/dev/null 2>&1 &
		fi
	fi
}

ferma_servizi_desktop() {
	((SIMULA)) && return 0
	command -v kquitapp6 >/dev/null && kquitapp6 kwalletd6 >/dev/null 2>&1
	command -v kquitapp5 >/dev/null && kquitapp5 kwalletd5 >/dev/null 2>&1
	pkill -u "$UID" -x xfconfd >/dev/null 2>&1
	RIAVVIO_CONSIGLIATO=1
	return 0
}

esclusi_ripristino() {
	if [[ $1 == config ]]; then
		printf '%s\n' .local/state/migrazione-linux .local/share/migrazione-linux
		[[ -s $BK/elenchi/dconf.ini ]] && command -v dconf >/dev/null && printf '%s\n' .config/dconf/user
		if ((CROSS)); then
			printf '%s\n' ".local/share/$SRC_ID" ".config/$SRC_ID" .config/containers/storage.conf
		fi
	fi
}

estrai_archivio() {
	local c=$1 ar=$2 esct=$3 dec=() lista esist p
	shift 3
	[[ $ar == *.zst ]] && dec=(-I zstd)
	if ((SIMULA)); then
		log "  [anteprima] estrarrei ${ar##*/} nella home"
		return 0
	fi
	lista=$TMPD/membri-$c
	esist=$TMPD/esistenti-$c
	tar "${dec[@]}" -tf "$ar" "$@" >"$lista" 2>>"$LOG"
	while IFS= read -r p; do
		[[ $p == */ ]] && continue
		[[ -f $HOME/$p || -L $HOME/$p ]] && printf '%s\n' "$p"
	done <"$lista" >"$esist"
	if [[ -s $esist ]]; then
		mkdir -p "$PRECEDENTI"
		tar -C "$HOME" -cf "$PRECEDENTI/$c-sostituiti.tar" --no-recursion --verbatim-files-from -T "$esist" 2>>"$LOG"
	fi
	tar "${dec[@]}" -C "$HOME" -xSf "$ar" --exclude-from="$esct" "$@" 2> >(tee -a "$LOG" >&2)
}

# ripristina_categoria CATEGORIA [radici...]
ripristina_categoria() {
	local c=$1 esc esct p src=() rel=() rc=0 ar n s
	shift
	local radici=("$@")
	titolo "${CAT_NOME[$c]}"
	esc=$TMPD/rip-$c.rsync
	esct=$TMPD/rip-$c.tar
	: >"$esc"
	: >"$esct"
	while IFS= read -r p; do
		[[ -n $p ]] || continue
		printf '/%s\n' "$p" >>"$esc"
		printf '%s\n' "$p" >>"$esct"
	done < <(esclusi_ripristino "$c")
	if [[ -d $BK/dati/$c ]]; then
		src=("$BK/dati/$c/")
		if ((${#radici[@]})); then
			src=()
			rel=(-R)
			for p in "${radici[@]}"; do [[ -e $BK/dati/$c/$p || -L $BK/dati/$c/$p ]] && src+=("$BK/dati/$c/./$p"); done
			((${#src[@]})) || { log "  niente da ripristinare"; return 0; }
		fi
		if ((SIMULA)); then
			read -r n s < <(LC_ALL=C rsync -aSn --no-h "${rel[@]}" --stats --exclude-from="$esc" "${src[@]}" "$HOME/" 2>/dev/null |
				awk -F': ' '$1 == "Number of regular files transferred" { f = $2 } $1 == "Total transferred file size" { s = $2 } END { gsub(/[^0-9]/, "", f); gsub(/[^0-9]/, "", s); print f + 0, s + 0 }')
			fatto "$(nome_breve "$c"): copierei ${n:-0} file ($(umano "${s:-0}"))"
			return 0
		fi
		if command -v rsync >/dev/null; then
			rsync_avanzamento -aS "${rel[@]}" --backup --backup-dir="$PRECEDENTI/$c" --exclude-from="$esc" "${src[@]}" "$HOME/"
			rc=$?
		else
			avviso "rsync non disponibile: copio con tar senza salvare i file sostituiti"
			if ((${#radici[@]})); then
				tar -C "$BK/dati/$c" -cf - --exclude-from="$esct" -- "${radici[@]}" | tar -C "$HOME" -xf -
			else
				tar -C "$BK/dati/$c" -cf - --exclude-from="$esct" . | tar -C "$HOME" -xf -
			fi
			rc=$?
		fi
	elif ar=$(archivio_di "$c"); then
		estrai_archivio "$c" "$ar" "$esct" "${radici[@]}"
		rc=$?
	else
		avviso "$(nome_breve "$c"): nella copia non ci sono dati"
		return 1
	fi
	case $rc in
	0) fatto "ripristino: $(nome_breve "$c")" ;;
	23 | 24) avviso "ripristino di $(nome_breve "$c"): alcuni file non sono stati copiati, vedi il registro" ;;
	*) avviso "ripristino di $(nome_breve "$c") non riuscito (codice $rc)" ;;
	esac
}

passo_installazioni() {
	local serve=() pk=() n m p repo=() snaps=() id inst origin branch nome remote k refs r ref
	local -A gruppi=() remoti=()
	titolo "Programmi e app"
	# Strumenti che servono al ripristino stesso.
	command -v rsync >/dev/null || serve+=(rsync)
	if copia_cifrata >/dev/null && { cat_sel segreti || cat_sel rete; }; then command -v gpg >/dev/null || serve+=(gpg); fi
	compgen -G "$BK/archivi/*.zst" >/dev/null && { command -v zstd >/dev/null || serve+=(zstd); }
	if cat_sel flatpakapp || cat_sel flatpak; then command -v flatpak >/dev/null || serve+=(flatpak); fi
	if cat_sel distrobox; then
		command -v distrobox >/dev/null || serve+=(distrobox)
		gestore_container >/dev/null || serve+=(podman)
	fi
	if cat_sel brew && ! command -v brew >/dev/null; then
		command -v git >/dev/null || serve+=(git)
		command -v curl >/dev/null || serve+=(curl)
	fi
	if sel strumenti pipx && ! command -v pipx >/dev/null; then serve+=(pipx); fi
	for n in "${serve[@]}"; do
		m=$(pacchetto_strumento "$n" "$FAMIGLIA")
		pk+=("${m:-$n}")
	done
	while IFS= read -r p; do
		case $p in
		snap:*) snaps+=("${p#snap:}") ;;
		aur:* | assente:* | snapinfo:*) ;;
		*) repo+=("$p") ;;
		esac
	done < <(voci_di programmi)
	[[ $PKG == apt ]] && ((${#pk[@]} + ${#repo[@]})) && root_accoda "aggiornamento dell'elenco dei pacchetti" apt-get update
	accoda_pacchetti "${pk[@]}" "${repo[@]}"
	for p in "${snaps[@]}"; do
		if [[ $(awk -F'\t' -v s="$p" '$1 == s { print $2 }' "$BK/elenchi/snap.tsv") == classic ]]; then
			root_accoda "Snap $p" snap install "$p" --classic
		else
			root_accoda "Snap $p" snap install "$p"
		fi
	done
	# App Flatpak di sistema: si installano come amministratore nello stesso blocco.
	if cat_sel flatpakapp && [[ -s $BK/elenchi/flatpak-app.tsv ]]; then
		while IFS=$'\t' read -r id origin inst branch nome; do
			sel flatpakapp "$id" || continue
			remote=$origin
			if command -v flatpak >/dev/null && ! in_righe "$origin" "$(flatpak remotes --"$inst" --columns=name 2>/dev/null)"; then
				remoti["$inst|$origin"]=$(awk -F'\t' -v n="$origin" -v i="$inst" '$1 == n && index($3, i) { print $2; exit }' "$BK/elenchi/flatpak-remote.tsv" 2>/dev/null)
			fi
			gruppi["$inst|$remote"]+="$id//${branch:-stable}"$'\n'
		done <"$BK/elenchi/flatpak-app.tsv"
		if [[ -s $BK/elenchi/flatpak-runtime.tsv ]]; then
			while IFS=$'\t' read -r ref inst; do
				sel flatpakapp "rt:$ref" || continue
				gruppi["$inst|flathub"]+="$ref"$'\n'
			done <"$BK/elenchi/flatpak-runtime.tsv"
		fi
		for k in "${!gruppi[@]}"; do
			inst=${k%%|*}
			remote=${k#*|}
			[[ $inst == system ]] || continue
			mapfile -t refs <<<"${gruppi[$k]%$'\n'}"
			r=$(printf '%q ' "${refs[@]}")
			local agg=""
			[[ $remote != flathub && -n ${remoti["$inst|$remote"]:-} ]] && agg="flatpak remote-add --system --if-not-exists $(q "$remote") $(q "${remoti["$inst|$remote"]}") 2>/dev/null; "
			root_accoda_sh "app Flatpak da $remote: ${#refs[@]}" \
				"flatpak remote-add --system --if-not-exists flathub https://dl.flathub.org/repo/flathub.flatpakrepo; ${agg}flatpak install --system -y --noninteractive $(q "$remote") $r || { e=0; for x in $r; do flatpak install --system -y --noninteractive $(q "$remote") \"\$x\" || flatpak install --system -y --noninteractive flathub \"\${x%%//*}\" || e=1; done; exit \$e; }"
		done
	fi
	if cat_sel brew && ! command -v brew >/dev/null; then
		root_accoda_sh "cartella di Homebrew ($BREW_PREFIX)" "mkdir -p $(q "$BREW_PREFIX") && chown -R $(q "$UTENTE"): /home/linuxbrew"
	fi
	root_esegui "Installazione di programmi e app"
	hash -r
	# AUR: si compila come utente.
	local aur=()
	while IFS= read -r p; do [[ $p == aur:* ]] && aur+=("${p#aur:}"); done < <(voci_di programmi)
	if ((${#aur[@]})) && [[ -n $AUR ]]; then
		if ((SIMULA)); then
			fatto "da AUR: ${aur[*]}"
		elif [[ -n ${MIGR_ASKPASS:-} ]]; then
			if SUDO_ASKPASS=$MIGR_ASKPASS run "$AUR" -S --needed --noconfirm --sudoloop --sudoflags=-A "${aur[@]}"; then fatto "da AUR: ${aur[*]}"; else avviso "programmi AUR non installati: ${aur[*]}"; fi
		elif [[ -t 0 ]]; then
			if run "$AUR" -S --needed --noconfirm "${aur[@]}"; then fatto "da AUR: ${aur[*]}"; else avviso "programmi AUR non installati: ${aur[*]}"; fi
		else
			manuale "Installa da AUR: $AUR -S ${aur[*]}"
		fi
	fi
	# App Flatpak per l'utente.
	for k in "${!gruppi[@]}"; do
		inst=${k%%|*}
		remote=${k#*|}
		[[ $inst == user ]] || continue
		mapfile -t refs <<<"${gruppi[$k]%$'\n'}"
		command -v flatpak >/dev/null || { ((SIMULA)) && fatto "app Flatpak per l'utente: ${#refs[@]}"; continue; }
		run flatpak remote-add --user --if-not-exists flathub https://dl.flathub.org/repo/flathub.flatpakrepo
		if run flatpak install --user -y --noninteractive "$remote" "${refs[@]}" </dev/null; then
			fatto "app Flatpak per l'utente: ${#refs[@]}"
		else
			for r in "${refs[@]}"; do
				run flatpak install --user -y --noninteractive "$remote" "$r" </dev/null ||
					run flatpak install --user -y --noninteractive flathub "${r%%//*}" </dev/null ||
					avviso "app Flatpak non installata: ${r%%//*}"
			done
		fi
	done
	ripristina_override_utente
}

ripristina_override_utente() {
	local src stage dst
	cat_sel flatpakapp || return 0
	src=$BK/elenchi/flatpak-override-utente
	compgen -G "$src/*" >/dev/null || return 0
	stage=$TMPD/override-utente
	rm -rf -- "$stage"
	cp -R -- "$src" "$stage"
	riscrivi_percorsi "$stage" >/dev/null
	dst=${XDG_DATA_HOME:-$HOME/.local/share}/flatpak/overrides
	run mkdir -p "$dst" && run cp -f -- "$stage"/* "$dst/" && fatto "permessi personalizzati delle app Flatpak (utente)"
}

accoda_override_sistema() {
	local src stage f
	cat_sel flatpakapp || return 0
	src=$BK/elenchi/flatpak-override-sistema
	compgen -G "$src/*" >/dev/null || return 0
	stage=$TMPD/override-sistema
	rm -rf -- "$stage"
	cp -R -- "$src" "$stage"
	riscrivi_percorsi "$stage" >/dev/null
	chmod -R a+rX "$stage"
	for f in "$stage"/*; do
		root_accoda "permessi Flatpak di sistema per ${f##*/}" install -D -m 644 "$f" "/var/lib/flatpak/overrides/${f##*/}"
	done
}

passo_config() {
	local radici=() id
	while IFS= read -r id; do
		case $id in
		_base) radici+=(.config .local) ;;
		*) radici+=("$id") ;;
		esac
	done < <(voci_di config)
	((${#radici[@]})) || return 0
	ferma_plasma
	ferma_servizi_desktop
	ripristina_categoria config "${radici[@]}"
	disattiva_timer_copiato
	if [[ -s $BK/elenchi/dconf.ini ]] && command -v dconf >/dev/null; then
		if ((SIMULA)); then
			fatto "impostazioni dconf (GNOME e app GTK)"
		elif dconf load / <"$BK/elenchi/dconf.ini" 2>>"$LOG"; then
			fatto "impostazioni dconf (GNOME e app GTK)"
		elif file_dalla_copia config .config/dconf/user "$TMPD/dconf-user"; then
			mkdir -p "$HOME/.config/dconf"
			[[ -f $HOME/.config/dconf/user ]] && { mkdir -p "$PRECEDENTI/config/.config/dconf"; cp -p "$HOME/.config/dconf/user" "$PRECEDENTI/config/.config/dconf/user"; }
			cp -f -- "$TMPD/dconf-user" "$HOME/.config/dconf/user"
			fatto "impostazioni dconf (GNOME e app GTK), copiate dal file salvato"
		else
			avviso "impostazioni dconf non caricate"
		fi
	fi
}

disattiva_timer_copiato() {
	[[ -e $HOME/.config/systemd/user/timers.target.wants/migrazione-linux.timer ]] || return 0
	run systemctl --user disable migrazione-linux.timer
	manuale "La copia automatica del vecchio sistema non è stata riattivata, per non sovrascrivere la copia appena usata. Riattivala dal programma quando sei soddisfatto del nuovo sistema."
}

# Blocco con le personalizzazioni della shell, ricreato a ogni ripristino.
scrivi_blocco_shell() { # file contenuto
	local f=$1 tmp
	tmp=$(mktemp "$TMPD/shell.XXXXXX")
	[[ -f $f ]] && awk '/^# >>> Migrazione Linux >>>/ { salta = 1; next } /^# <<< Migrazione Linux <<</ { salta = 0; next } !salta' "$f" >"$tmp"
	{
		printf '\n# >>> Migrazione Linux >>>\n'
		printf '# Personalizzazioni portate dal vecchio sistema (%s, %s).\n' "$SRC_NOME" "$DATA"
		printf '%s\n' "$2"
		printf '# <<< Migrazione Linux <<<\n'
	} >>"$tmp"
	mkdir -p "$(dirname "$f")"
	cat "$tmp" >"$f"
}

init_strumento() { # strumento shell
	case $1:$2 in
	starship:bash | starship:zsh) printf 'command -v starship >/dev/null && eval "$(starship init %s)"\n' "$2" ;;
	atuin:bash | atuin:zsh) printf 'command -v atuin >/dev/null && eval "$(atuin init %s)"\n' "$2" ;;
	zoxide:bash | zoxide:zsh) printf 'command -v zoxide >/dev/null && eval "$(zoxide init %s)"\n' "$2" ;;
	direnv:bash | direnv:zsh) printf 'command -v direnv >/dev/null && eval "$(direnv hook %s)"\n' "$2" ;;
	fzf:bash | fzf:zsh) printf 'command -v fzf >/dev/null && eval "$(fzf --%s 2>/dev/null)"\n' "$2" ;;
	starship:fish) printf 'type -q starship; and starship init fish | source\n' ;;
	atuin:fish) printf 'type -q atuin; and atuin init fish | source\n' ;;
	zoxide:fish) printf 'type -q zoxide; and zoxide init fish | source\n' ;;
	direnv:fish) printf 'type -q direnv; and direnv hook fish | source\n' ;;
	fzf:fish) printf 'type -q fzf; and fzf --fish 2>/dev/null | source\n' ;;
	esac
}

# Toglie le righe che caricano file di sistema assenti qui (per esempio
# ". /etc/bashrc", che esiste solo su Fedora).
filtra_sorgenti_assenti() {
	local riga f
	while IFS= read -r riga; do
		if [[ $riga =~ ^[[:space:]]*(\.|source)[[:space:]]+(/(etc|usr)/[^[:space:];]+)[[:space:]]*$ ]]; then
			f=${BASH_REMATCH[2]}
			[[ -e $f ]] || continue
		fi
		printf '%s\n' "$riga"
	done
}

passo_shell() {
	local id f vecchio nuovo aggiunte t=$TMPD/shell-rip extra_bash="" extra_fish="" riga nome s finale vecchia
	titolo "${CAT_NOME[shell]}"
	mkdir -p "$t"
	while IFS= read -r id; do
		case $id in
		alias:*)
			nome=${id#alias:}
			riga=$(grep -m1 "^alias $nome=" "$BK/elenchi/shell.txt")
			extra_bash+="$riga"$'\n'
			[[ $riga == *'$('* || $riga == *'${'* ]] || extra_fish+="$riga"$'\n'
			;;
		avvio:*)
			s=${id#avvio:}
			extra_bash+=$(init_strumento "$s" bash)$'\n'
			extra_fish+=$(init_strumento "$s" fish)$'\n'
			;;
		esac
	done < <(voci_di shell)
	# Unione dei file della shell.
	while IFS= read -r id; do
		[[ $id == unisci:* ]] || continue
		f=${id#unisci:}
		vecchio=$t/${f//\//_}
		file_dalla_copia config "$f" "$vecchio" || continue
		if [[ -f $PRECEDENTI/config/$f ]]; then
			nuovo=$PRECEDENTI/config/$f
		elif [[ -f $PRECEDENTI/config-sostituiti.tar ]] && tar -xOf "$PRECEDENTI/config-sostituiti.tar" -- "$f" >"$t/nuovo" 2>/dev/null && [[ -s $t/nuovo ]]; then
			nuovo=$t/nuovo-${f//\//_}
			mv -f -- "$t/nuovo" "$nuovo"
		elif [[ -f $HOME/$f ]] && ! cmp -s "$HOME/$f" "$vecchio"; then
			mkdir -p "$PRECEDENTI/shell/$(dirname "$f")"
			cp -p -- "$HOME/$f" "$PRECEDENTI/shell/$f"
			nuovo=$PRECEDENTI/shell/$f
		else
			continue
		fi
		aggiunte=$(righe_aggiunte "$BK/elenchi/skel/$f" "$vecchio" "$nuovo" | awk '/^# >>> Migrazione Linux >>>/ { s = 1 } !s { print } /^# <<< Migrazione Linux <<</ { s = 0 }' | filtra_sorgenti_assenti)
		if [[ $f != *.fish ]] && ! bash -n <<<"$aggiunte" 2>/dev/null; then
			# Righe isolate da un blocco (if, for...): uso il file completo, senza
			# le righe che caricano file di sistema che qui non esistono.
			aggiunte=$(filtra_sorgenti_assenti <"$vecchio")
			if ! bash -n <<<"$aggiunte" 2>/dev/null; then
				avviso "~/$f: non sono riuscito a unire i file, resta la tua versione completa"
				continue
			fi
		fi
		if ((SIMULA)); then
			fatto "~/$f: tengo quello di $DISTRO_NOME e aggiungo $(grep -cv '^[[:space:]]*$' <<<"$aggiunte") righe tue"
			continue
		fi
		cp -p -- "$nuovo" "$HOME/$f"
		[[ $f == .bashrc ]] && { aggiunte+=$'\n'$extra_bash; extra_bash=""; }
		scrivi_blocco_shell "$HOME/$f" "$aggiunte"
		fatto "~/$f: tenuto quello di $DISTRO_NOME con le tue righe in fondo (la tua versione completa è nella copia)"
	done < <(voci_di shell)
	# Alias e strumenti rimasti: vanno nel .bashrc.
	if [[ -n ${extra_bash//[[:space:]]/} ]]; then
		if ((SIMULA)); then
			fatto "alias e strumenti del terminale aggiunti a ~/.bashrc"
		else
			local corrente=""
			[[ -f $HOME/.bashrc ]] && corrente=$(awk '/^# >>> Migrazione Linux >>>/ { s = 1; next } /^# <<< Migrazione Linux <<</ { s = 0; next } s' "$HOME/.bashrc" | grep -v '^# Personalizzazioni portate')
			scrivi_blocco_shell "$HOME/.bashrc" "$corrente"$'\n'"$extra_bash"
			fatto "alias e strumenti del terminale aggiunti a ~/.bashrc"
		fi
	fi
	# Se la shell di accesso resta diversa, porta alias e variabili anche lì.
	vecchia=${SRC_SHELL##*/}
	finale=${SHELL_LOGIN##*/}
	sel sistema shell && finale=$vecchia
	if [[ $vecchia == bash && $finale == fish ]]; then
		riga=$( {
			for f in .bashrc .bash_aliases; do
				file_dalla_copia config "$f" "$t/tr" 2>/dev/null && grep -E '^[[:space:]]*(alias [A-Za-z0-9_.-]+=|export [A-Za-z_][A-Za-z0-9_]*=)' "$t/tr"
			done
		} | grep -vE '\$\{|`|&&|\|\||\[\[' | sed 's/^[[:space:]]*//')
		riga+=$'\n'$extra_fish
		if [[ -n ${riga//[[:space:]]/} ]]; then
			if ((SIMULA)); then
				fatto "alias e variabili di bash copiati per fish"
			else
				mkdir -p "$HOME/.config/fish/conf.d"
				{
					printf '# Alias e variabili portati da bash dal vecchio sistema (Migrazione Linux).\n'
					printf '%s\n' "$riga"
				} >"$HOME/.config/fish/conf.d/migrazione-linux.fish"
				fatto "alias e variabili di bash copiati per fish (~/.config/fish/conf.d/migrazione-linux.fish)"
			fi
		fi
	fi
}

passo_segreti() {
	local stage radici=() n
	titolo "${CAT_NOME[segreti]}"
	mapfile -t radici < <(voci_di segreti)
	((${#radici[@]})) || return 0
	if [[ ! -f $BK/segreti.tar.gpg ]]; then
		((SIMULA)) || ferma_servizi_desktop
		ripristina_categoria segreti "${radici[@]}"
		return
	fi
	if [[ -z $PASSWORD ]]; then
		avviso "chiavi e password saltate: manca la password della copia"
		return 1
	fi
	if ((SIMULA)); then
		n=$(gpg_decifra "$BK/segreti.tar.gpg" | tar -tf - 2>/dev/null | wc -l)
		fatto "chiavi e password: la password è corretta, ripristinerei $n elementi"
		return 0
	fi
	ferma_servizi_desktop
	stage=$(crea_staging) || return 1
	if gpg_decifra "$BK/segreti.tar.gpg" | tar -C "$stage" -xf - -- "${radici[@]}" 2>>"$LOG"; then
		rsync -a --backup --backup-dir="$PRECEDENTI/segreti" "$stage/" "$HOME/" 2> >(tee -a "$LOG" >&2) &&
			fatto "chiavi, portachiavi e password salvate"
	else
		avviso "chiavi e password: decifratura non riuscita"
	fi
	rm -rf -- "$stage"
}

# Decifra i dati di rete in una cartella leggibile dall'amministratore e
# accoda la loro installazione nel blocco finale.
RETE_STAGE=""
prepara_stage_rete() {
	local stage
	[[ -n $RETE_STAGE ]] && return 0
	[[ -f $BK/rete.tar.gpg || -f $BK/rete.tar ]] || return 1
	stage=$(mktemp -d "$TMPD/rete.XXXXXX")
	if [[ -f $BK/rete.tar.gpg ]]; then
		[[ -n $PASSWORD ]] || { avviso "dati di rete e di sistema saltati: manca la password della copia"; return 1; }
		gpg_decifra "$BK/rete.tar.gpg" | tar -C "$stage" -xf - || { avviso "dati di rete: decifratura non riuscita"; return 1; }
	else
		tar -C "$stage" -xf "$BK/rete.tar" || { avviso "dati di rete: archivio illeggibile"; return 1; }
	fi
	riscrivi_percorsi "$stage" >/dev/null
	RETE_STAGE=$stage
}

accoda_rete() {
	local stage dst=/etc/NetworkManager/system-connections f n=0 mac_qui
	cat_sel rete || return 0
	prepara_stage_rete || return 0
	stage=$RETE_STAGE
	if sel rete wifi && [[ -d $stage/etc/NetworkManager/system-connections ]]; then
		if [[ -d /etc/NetworkManager ]]; then
			for f in "$stage"/etc/NetworkManager/system-connections/*; do
				[[ -f $f ]] || continue
				((n++))
			done
			((n)) && root_accoda_sh "connessioni di rete ($n, quelle già presenti non vengono toccate)" \
				"cd $(q "$stage/etc/NetworkManager/system-connections") && for f in *; do [ -e $(q "$dst")/\"\$f\" ] || install -D -m 600 -o root -g root \"\$f\" $(q "$dst")/\"\$f\"; done; nmcli connection reload 2>/dev/null; true"
		else
			avviso "NetworkManager non presente: connessioni di rete non ripristinate"
		fi
	fi
	if sel rete bluetooth && [[ -d $stage/var/lib/bluetooth ]]; then
		mac_qui=$(timeout 5 bluetoothctl list 2>/dev/null | awk '/^Controller/ { print $2; exit }')
		if [[ -n $mac_qui && -d $stage/var/lib/bluetooth/${mac_qui^^} ]]; then
			root_accoda_sh "dispositivi Bluetooth associati" \
				"mkdir -p /var/lib/bluetooth && cp -a $(q "$stage/var/lib/bluetooth/${mac_qui^^}") /var/lib/bluetooth/ && chown -R root:root /var/lib/bluetooth && systemctl try-restart bluetooth.service"
		else
			manuale "Dispositivi Bluetooth: l'adattatore è diverso (o spento), riassociali dalle impostazioni."
		fi
	fi
	if sel rete sshhost && compgen -G "$stage/etc/ssh/ssh_host_*" >/dev/null; then
		root_accoda_sh "identità SSH del computer" \
			"for f in $(q "$stage")/etc/ssh/ssh_host_*; do b=\${f##*/}; case \$b in *.pub) m=644 ;; *) m=600 ;; esac; install -m \$m -o root -g root \"\$f\" /etc/ssh/\"\$b\"; done; systemctl try-restart sshd.service ssh.service 2>/dev/null; true"
	fi
	if sel rete tailscale && [[ -f $stage/var/lib/tailscale/tailscaled.state ]]; then
		if command -v tailscaled >/dev/null || command -v tailscale >/dev/null; then
			root_accoda_sh "identità Tailscale del computer" \
				"systemctl stop tailscaled.service 2>/dev/null; install -D -m 600 -o root -g root $(q "$stage/var/lib/tailscale/tailscaled.state") /var/lib/tailscale/tailscaled.state && systemctl enable --now tailscaled.service"
		else
			manuale "Tailscale non è installato: installalo e ripeti il ripristino della voce Identità Tailscale."
		fi
	fi
	if sel rete stampanti && [[ -f $stage/etc/cups/printers.conf ]]; then
		if [[ -d /etc/cups ]]; then
			root_accoda_sh "stampanti" \
				"systemctl stop cups.service 2>/dev/null; install -m 600 -o root -g lp $(q "$stage/etc/cups/printers.conf") /etc/cups/printers.conf 2>/dev/null || install -m 600 $(q "$stage/etc/cups/printers.conf") /etc/cups/printers.conf; [ -d $(q "$stage/etc/cups/ppd") ] && cp -a $(q "$stage/etc/cups/ppd") /etc/cups/; systemctl enable --now cups.service cups.socket 2>/dev/null; true"
		else
			manuale "CUPS non è installato: installalo e riaggiungi le stampanti (elenco in elenchi/stampanti.txt)."
		fi
	fi
	if sel rete iwd && [[ -d $stage/var/lib/iwd ]] && [[ -d /var/lib/iwd ]]; then
		root_accoda_sh "reti Wi-Fi di iwd" "cp -an $(q "$stage/var/lib/iwd")/. /var/lib/iwd/ && systemctl try-restart iwd.service"
	fi
}

riscrivi_percorsi() {
	local p re nuovo f n=0 radici=() r
	local opz_grep=(--exclude-dir=Cache --exclude-dir=cache --exclude-dir=CacheStorage
		"--exclude-dir=Code Cache" --exclude-dir=GPUCache --exclude-dir=node_modules
		--exclude-dir=.git --exclude-dir=steamapps --exclude-dir=compatdata
		--exclude-dir=containers --exclude-dir=flatpak --exclude-dir=Trash
		--exclude-dir=wineprefixes --exclude-dir=pfx --exclude-dir=drive_c
		"--exclude=Secure Preferences" "--exclude=*.sqlite*")
	((${#VECCHI_PREFISSI[@]})) || { echo 0; return 0; }
	for r; do [[ -e $r ]] && radici+=("$r"); done
	((${#radici[@]})) || { echo 0; return 0; }
	nuovo=$(sed_sost "$HOME")
	for p in "${VECCHI_PREFISSI[@]}"; do
		re=$(sed_re "$p")
		while IFS= read -r -d '' f; do
			if ((SIMULA)) || sed -i "s|$re|$nuovo|g" -- "$f"; then ((n++)); fi
		done < <(grep -rIlZF "${opz_grep[@]}" -e "$p" -- "${radici[@]}" 2>/dev/null)
	done
	echo "$n"
}

passo_percorsi() {
	local radici=() f n
	sel controlli percorsi || return 0
	((${#VECCHI_PREFISSI[@]})) || return 0
	titolo "Percorsi del vecchio sistema"
	if cat_sel config; then
		while IFS= read -r f; do
			case $f in
			_base) radici+=("$HOME/.config" "$HOME/.local/share" "$HOME/.local/state" "$HOME/.local/bin") ;;
			*) radici+=("$HOME/$f") ;;
			esac
		done < <(voci_di config)
	fi
	cat_sel flatpak && radici+=("$HOME/.var/app")
	if cat_sel giochi; then
		while IFS= read -r f; do radici+=("$HOME/$f/config" "$HOME/$f/steamapps/libraryfolders.vdf"); done < <(voci_di giochi)
		radici+=("$HOME/.local/share/lutris")
	fi
	((${#radici[@]})) || return 0
	log "  aggiorno ${VECCHI_PREFISSI[*]} → $HOME nei file di configurazione..."
	n=$(riscrivi_percorsi "${radici[@]}")
	fatto "percorsi aggiornati in $n file di configurazione"
}

passo_profili() {
	local nome cmd id nat fp sn c nativo=0 flatpakok=0 dati=() da a trovato
	cat_sel profili || return 0
	titolo "${CAT_NOME[profili]}"
	trovato=0
	while IFS='|' read -r nome cmd id nat fp sn; do
		sel profili "$nome" || continue
		nativo=0
		flatpakok=0
		for c in $cmd; do command -v "$c" >/dev/null && nativo=1; done
		command -v flatpak >/dev/null && flatpak info "$id" >/dev/null 2>&1 && flatpakok=1
		dati=()
		[[ -n $(ls -A "$HOME/$nat" 2>/dev/null) ]] && dati+=(nativo)
		[[ -n $(ls -A "$HOME/$fp" 2>/dev/null) ]] && dati+=(flatpak)
		[[ $sn != - && -n $(ls -A "$HOME/$sn" 2>/dev/null) ]] && dati+=(snap)
		((${#dati[@]})) || continue
		{ ((nativo)) && in_lista nativo "${dati[@]}"; } && continue
		{ ((flatpakok)) && in_lista flatpak "${dati[@]}"; } && continue
		if ((nativo)); then a=$nat
		elif ((flatpakok)); then a=$fp
		else continue; fi
		case ${dati[0]} in nativo) da=$nat ;; flatpak) da=$fp ;; snap) da=$sn ;; esac
		[[ $da == "$a" ]] && continue
		trovato=1
		if ((SIMULA)); then
			fatto "$nome: sposterei il profilo da ~/$da a ~/$a"
			continue
		fi
		if [[ -e $HOME/$a ]]; then
			mkdir -p "$PRECEDENTI/profili/$(dirname "$a")"
			mv -- "$HOME/$a" "$PRECEDENTI/profili/$a"
		fi
		mkdir -p "$HOME/$(dirname "$a")"
		if mv -- "$HOME/$da" "$HOME/$a"; then
			fatto "$nome: profilo spostato da ~/$da a ~/$a, dove lo cerca la versione installata qui"
		else
			avviso "$nome: profilo non spostato da ~/$da a ~/$a"
		fi
	done <<<"$TABELLA_PROFILI"
	((trovato)) || log "  ogni app trova già il suo profilo"
}

aggiungi_brew_alla_shell() {
	local bin=$BREW_PREFIX/bin/brew f
	[[ -e /etc/profile.d/brew.sh ]] && return 0
	for f in "$HOME/.bashrc" "$HOME/.zshrc" "$HOME/.config/fish/config.fish"; do
		case $f in
		*.zshrc) [[ -f $f || ${SHELL_LOGIN##*/} == zsh ]] || continue ;;
		*.fish) [[ -f $f || ${SHELL_LOGIN##*/} == fish ]] || continue ;;
		esac
		grep -qs 'brew shellenv' "$f" && continue
		((SIMULA)) && continue
		mkdir -p "${f%/*}"
		if [[ $f == *.fish ]]; then
			printf '\n# Homebrew (aggiunto da Migrazione Linux)\ntest -x %s; and %s shellenv | source\n' "$bin" "$bin" >>"$f"
		else
			printf '\n# Homebrew (aggiunto da Migrazione Linux)\n[ -x %s ] && eval "$(%s shellenv)"\n' "$bin" "$bin" >>"$f"
		fi
	done
}

passo_brew() {
	local bf=$TMPD/Brewfile id tipo nome n=0
	cat_sel brew || return 0
	titolo "${CAT_NOME[brew]}"
	: >"$bf"
	grep -E '^tap ' "$BK/elenchi/Brewfile" >>"$bf"
	while IFS= read -r id; do
		tipo=${id%%:*}
		nome=${id#*:}
		printf '%s "%s"\n' "$tipo" "$nome" >>"$bf"
		((n++))
	done < <(voci_di brew)
	((n)) || { log "  niente da installare"; return 0; }
	if ! command -v brew >/dev/null; then
		if ((SIMULA)); then
			fatto "installerei Homebrew in $BREW_PREFIX e $n pacchetti"
			return 0
		fi
		if [[ ! -w $BREW_PREFIX ]]; then
			avviso "Homebrew non installato: la cartella $BREW_PREFIX non è disponibile"
			manuale "Homebrew: installalo e poi esegui brew bundle install --file=\"$BK/elenchi/Brewfile\""
			return 1
		fi
		log "  installo Homebrew in $BREW_PREFIX..."
		if run git clone --depth=1 https://github.com/Homebrew/brew "$BREW_PREFIX/Homebrew"; then
			mkdir -p "$BREW_PREFIX/bin"
			ln -sf ../Homebrew/bin/brew "$BREW_PREFIX/bin/brew"
			PATH=$PATH:$BREW_PREFIX/bin
			run brew update --force --quiet
			aggiungi_brew_alla_shell
			fatto "Homebrew installato in $BREW_PREFIX"
		else
			avviso "installazione di Homebrew non riuscita"
			return 1
		fi
	fi
	if ((SIMULA)); then
		fatto "pacchetti Homebrew: $n"
	elif run brew bundle install --no-upgrade --file="$bf"; then
		fatto "pacchetti Homebrew: $n"
	else
		avviso "alcuni pacchetti Homebrew non sono stati installati, vedi il registro"
	fi
}

passo_strumenti() {
	local t
	cat_sel strumenti || return 0
	titolo "${CAT_NOME[strumenti]}"
	if sel strumenti pipx; then
		if command -v pipx >/dev/null; then
			if run pipx reinstall-all; then fatto "strumenti pipx reinstallati"; else avviso "alcuni strumenti pipx non sono stati reinstallati"; fi
		else
			avviso "pipx non disponibile: strumenti pipx non reinstallati"
		fi
	fi
	if sel strumenti uv; then
		if command -v uv >/dev/null; then
			while IFS= read -r t; do
				[[ -n $t ]] || continue
				run uv tool install --force --reinstall "$t" || avviso "strumento uv $t non reinstallato"
			done <"$BK/elenchi/uv-tool.txt"
			fatto "strumenti uv reinstallati"
		else
			avviso "uv non disponibile: strumenti uv non reinstallati"
		fi
	fi
}

passo_distrobox() {
	local m id nome img root immagine args pulito=0 v
	cat_sel distrobox || return 0
	titolo "${CAT_NOME[distrobox]}"
	if ! m=$(gestore_container); then
		((SIMULA)) && { fatto "ricreerei i container: $(voci_di distrobox | tr '\n' ' ')"; return 0; }
		avviso "podman non disponibile: container non ricreati"
		return 0
	fi
	while IFS= read -r id; do
		case $id in
		dbx:*)
			nome=${id#dbx:}
			IFS=$'\t' read -r _ img root < <(awk -F'\t' -v n="$nome" '$1 == n' "$BK/elenchi/distrobox.tsv")
			if ! command -v distrobox >/dev/null; then
				((SIMULA)) && { fatto "container $nome"; continue; }
				avviso "distrobox non disponibile: container $nome non ricreato"
				continue
			fi
			if [[ $root != 1 ]] && "$m" container inspect "$nome" >/dev/null 2>&1; then
				log "  $nome esiste già"
				continue
			fi
			if [[ $root == 1 && ! -t 0 ]]; then
				manuale "Container $nome (creato con --root): ricrealo con distrobox create --root --name $nome --image $img"
				continue
			fi
			immagine=$img
			if [[ $root != 1 && -f $BK/container/$nome.tar ]]; then
				run "$m" load -i "$BK/container/$nome.tar" && immagine=$(tag_container "$nome")
			else
				pulito=1
			fi
			args=(--yes --name "$nome" --image "$immagine")
			[[ $root == 1 ]] && args+=(--root)
			if run distrobox create "${args[@]}" </dev/null; then fatto "container $nome"; else avviso "container $nome non creato"; fi
			;;
		vol:*)
			v=${id#vol:}
			[[ $m == podman ]] || { avviso "volume $v: serve podman"; continue; }
			if ((SIMULA)); then
				fatto "volume $v"
			elif { podman volume exists "$v" || run podman volume create "$v"; } && run podman volume import "$v" "$BK/container/volumi/$v.tar"; then
				fatto "volume $v"
			else
				avviso "volume $v non importato"
			fi
			;;
		esac
	done < <(voci_di distrobox)
	((pulito)) && manuale "I container ricreati dall'immagine originale sono puliti: reinstalla al loro interno i programmi che usavi."
}

# Cartelle scelte più, se richiesti, i file sciolti salvati nella copia.
radici_cartelle_scelte() {
	local r voci
	voci=$(voci_di cartelle)
	in_righe _sciolti "$voci" || { grep -vx _sciolti <<<"$voci"; return; }
	grep -vx _sciolti <<<"$voci"
	[[ -s $BK/stato/cartelle.radici ]] || return 0
	while IFS= read -r r; do
		[[ -n $r ]] || continue
		in_righe "$r" "$voci" && continue
		awk -F'\t' -v r="$r" '$1 == r { f = 1 } END { exit !f }' "$BK/stato/cartelle.voci" 2>/dev/null && continue
		printf '%s\n' "$r"
	done <"$BK/stato/cartelle.radici"
}

token_exec() {
	local riga=$1 tok
	while [[ -n $riga ]]; do
		riga=${riga#"${riga%%[![:space:]]*}"}
		[[ -n $riga ]] || break
		if [[ $riga == \"* ]]; then
			tok=${riga#\"}
			tok=${tok%%\"*}
			riga=${riga#\"*\"}
		else
			tok=${riga%%[[:space:]]*}
			riga=${riga#"$tok"}
		fi
		printf '%s\n' "$tok"
	done
}

primo_eseguibile() { # file .desktop → comando e indice nella riga Exec
	local riga t toks=() i=0
	riga=$(grep -m1 '^Exec=' "$1") || return 1
	mapfile -t toks < <(token_exec "${riga#Exec=}")
	while ((i < ${#toks[@]})); do
		t=${toks[i]}
		[[ $t == env || $t =~ ^[A-Za-z_][A-Za-z0-9_]*= ]] || break
		((i++))
	done
	[[ -n ${toks[i]:-} ]] || return 1
	printf '%s\n' "${toks[i]}"
	if [[ ${toks[i]##*/} == flatpak ]]; then
		local dopo=0
		for t in "${toks[@]:i+1}"; do
			if ((dopo)); then
				[[ $t == -* ]] && continue
				printf 'flatpak-app:%s\n' "$t"
				break
			fi
			[[ $t == run ]] && dopo=1
		done
	fi
}

eseguibile_esiste() { if [[ $1 == /* ]]; then [[ -x $1 ]]; else command -v "$1" >/dev/null; fi; }

sostituto_eseguibile() {
	local b=${1##*/} c
	for c in "$b" "${b#"$SRC_ID"-}"; do
		[[ -n $c && $c != "$1" ]] && command -v "$c" >/dev/null && { printf '%s' "$c"; return 0; }
	done
	return 1
}

passo_voci_orfane() {
	local dir f q n=0 sost=0 rel exe app nuovo righe
	sel controlli voci || return 0
	titolo "Avvio automatico e voci del menu"
	q=$PRECEDENTI/voci-disattivate
	for dir in "$HOME/.config/autostart" "$HOME/.local/share/applications"; do
		for f in "$dir"/*.desktop; do
			righe=$(primo_eseguibile "$f") || continue
			exe=$(head -n 1 <<<"$righe")
			app=$(sed -n 's/^flatpak-app://p' <<<"$righe")
			if eseguibile_esiste "$exe"; then
				[[ -z $app ]] && continue
				command -v flatpak >/dev/null && flatpak info "$app" >/dev/null 2>&1 && continue
			elif nuovo=$(sostituto_eseguibile "$exe"); then
				((SIMULA)) || sed -i "s|^Exec=$(sed_re "$exe")|Exec=$(sed_sost "$nuovo")|; s|^TryExec=$(sed_re "$exe")|TryExec=$(sed_sost "$nuovo")|" "$f"
				((sost++))
				log "  ${f##*/}: $exe → $nuovo"
				continue
			fi
			rel=${dir#"$HOME"/}
			run mkdir -p "$q/$rel" && run mv -f -- "$f" "$q/$rel/" && ((n++))
			log "  disattivata: ~/$rel/${f##*/}"
		done
	done
	((sost)) && fatto "$sost voci adattate ai comandi di questo sistema"
	((n)) && avviso "$n voci di avvio automatico o del menu puntavano a programmi assenti: le ho spostate in $q"
	((n + sost)) || log "  nessuna voce da sistemare"
}

passo_sfondi() {
	local orig copia dest n=0 f
	sel controlli sfondi || return 0
	[[ -s $BK/elenchi/sfondi.tsv ]] || return 0
	titolo "Sfondi"
	while IFS=$'\t' read -r orig copia; do
		[[ -n $orig && ! -e $orig && -e $BK/elenchi/sfondi/$copia ]] || continue
		dest=${XDG_DATA_HOME:-$HOME/.local/share}/wallpapers/migrazione/${copia#*-}
		if ((SIMULA)); then
			fatto "sfondo ${orig##*/} copiato in $dest"
			continue
		fi
		mkdir -p "${dest%/*}"
		cp -a -- "$BK/elenchi/sfondi/$copia" "$dest"
		for f in "$HOME/.config/plasma-org.kde.plasma.desktop-appletsrc" "$HOME/.config/kscreenlockerrc"; do
			[[ -f $f ]] && sed -i "s|$(sed_re "$orig")|$(sed_sost "$dest")|g" "$f"
		done
		if command -v gsettings >/dev/null; then
			for f in "org.gnome.desktop.background picture-uri" "org.gnome.desktop.background picture-uri-dark" "org.gnome.desktop.screensaver picture-uri"; do
				# shellcheck disable=SC2086
				[[ $(gsettings get $f 2>/dev/null) == *"$orig"* ]] && gsettings set $f "file://$dest" 2>/dev/null
			done
		fi
		((n++))
	done <"$BK/elenchi/sfondi.tsv"
	((n)) && fatto "$n sfondi recuperati in ~/.local/share/wallpapers/migrazione"
}

tema_presente() { # tipo nome
	local d
	case $1 in
	icone)
		for d in "$HOME/.local/share/icons" "$HOME/.icons" /usr/share/icons; do [[ -d $d/$2 ]] && return 0; done
		;;
	aspetto)
		for d in "$HOME/.local/share/plasma/look-and-feel" /usr/share/plasma/look-and-feel; do [[ -d $d/$2 ]] && return 0; done
		;;
	colori)
		for d in "$HOME/.local/share/color-schemes" /usr/share/color-schemes; do [[ -f $d/$2.colors ]] && return 0; done
		;;
	plasma)
		[[ $2 == default ]] && return 0
		for d in "$HOME/.local/share/plasma/desktoptheme" /usr/share/plasma/desktoptheme; do [[ -d $d/$2 ]] && return 0; done
		;;
	gtk)
		for d in "$HOME/.themes" "$HOME/.local/share/themes" /usr/share/themes; do [[ -d $d/$2 ]] && return 0; done
		;;
	font)
		[[ -n $(fc-list "$2" family 2>/dev/null) ]] && return 0
		;;
	esac
	return 1
}

valore_ini() { # file chiave → primo valore
	[[ -f $1 ]] && awk -F= -v k="$2" '$1 == k { sub(/^[^=]*=/, ""); print; exit }' "$1"
}

passo_temi() {
	local v mancanti=() f
	sel controlli temi || return 0
	titolo "Temi, icone e caratteri"
	if ((SIMULA)); then
		fatto "controllerei temi, icone e caratteri dopo il ripristino"
		return 0
	fi
	v=$(valore_ini "$HOME/.config/kdeglobals" LookAndFeelPackage)
	[[ -n $v ]] && ! tema_presente aspetto "$v" && mancanti+=("stile globale di Plasma $v")
	v=$(valore_ini "$HOME/.config/kdeglobals" Theme)
	[[ -n $v ]] && ! tema_presente icone "$v" && mancanti+=("tema di icone $v")
	v=$(valore_ini "$HOME/.config/kdeglobals" ColorScheme)
	[[ -n $v ]] && ! tema_presente colori "$v" && mancanti+=("schema di colori $v")
	v=$(valore_ini "$HOME/.config/kcminputrc" cursorTheme)
	[[ -n $v ]] && ! tema_presente icone "$v" && mancanti+=("tema del puntatore $v")
	v=$(awk -F= '/^\[Theme\]/ { t = 1; next } /^\[/ { t = 0 } t && $1 == "name" { print $2; exit }' "$HOME/.config/plasmarc" 2>/dev/null)
	[[ -n $v ]] && ! tema_presente plasma "$v" && mancanti+=("tema di Plasma $v")
	for f in "$HOME/.config/gtk-3.0/settings.ini" "$HOME/.config/gtk-4.0/settings.ini"; do
		v=$(valore_ini "$f" gtk-theme-name)
		[[ -n $v ]] && ! tema_presente gtk "$v" && ! in_lista "tema GTK $v" "${mancanti[@]}" && mancanti+=("tema GTK $v")
	done
	if command -v fc-list >/dev/null; then
		while IFS= read -r v; do
			[[ -n $v ]] || continue
			tema_presente font "$v" || in_lista "carattere $v" "${mancanti[@]}" || mancanti+=("carattere $v")
		done < <({
			grep -hE '^(font|fixed|smallestReadableFont|toolBarFont|menuFont|activeFont)=' "$HOME/.config/kdeglobals" 2>/dev/null | cut -d= -f2 | cut -d, -f1
			grep -h '^Font=' "$HOME"/.local/share/konsole/*.profile 2>/dev/null | cut -d= -f2 | cut -d, -f1
			valore_ini "$HOME/.config/gtk-3.0/settings.ini" gtk-font-name | sed 's/ [0-9.]*$//'
		} | sort -u)
	fi
	if ((${#mancanti[@]})); then
		avviso "elementi dell'aspetto non installati qui: ${mancanti[*]}. Installali dal gestore pacchetti o da Impostazioni → Aspetto → Scarica nuovi; nel frattempo il desktop usa quelli predefiniti."
	else
		fatto "temi, icone e caratteri presenti"
	fi
}

accoda_sistema() {
	local id v f mp riga E=$BK/elenchi g lista inizio
	cat_sel sistema || return 0
	while IFS= read -r id; do
		case $id in
		collegamento:*)
			v=${id#collegamento:}
			root_accoda_sh "collegamento $v → $HOME" "mkdir -p $(q "${v%/*}") && ln -sfn $(q "$HOME") $(q "$v")"
			;;
		fstab:*)
			mp=${id#fstab:}
			riga=$(awk -v m="$mp" '$2 == m' "$E/dischi.fstab" | head -n 1)
			riga=$(awk '{ if ($4 !~ /(^|,)nofail(,|$)/) $4 = $4 ",nofail"; print }' <<<"$riga")
			root_accoda_sh "disco dati in $mp (copia di fstab in /etc/fstab.prima-della-migrazione-$ORA)" \
				"[ -f /etc/fstab.prima-della-migrazione-$ORA ] || cp /etc/fstab /etc/fstab.prima-della-migrazione-$ORA; printf '%s\n' $(q "# Migrazione Linux $ORA") $(q "$riga") >>/etc/fstab && mkdir -p $(q "$mp") && systemctl daemon-reload && { mountpoint -q $(q "$mp") || mount $(q "$mp") || true; }"
			;;
		gruppi)
			lista=$(gruppi_mancanti | tr '\n' ' ')
			lista=${lista% }
			[[ -n $lista ]] || continue
			g=$(tr ' ' ',' <<<"$lista")
			root_accoda_sh "gruppi: $lista" \
				"for g in $lista; do grep -q \"^\$g:\" /etc/group || grep \"^\$g:\" /usr/lib/group >>/etc/group 2>/dev/null; done; usermod -aG $(q "$g") $(q "$UTENTE")"
			RIAVVIO_CONSIGLIATO=1
			;;
		shell)
			v=${SRC_SHELL##*/}
			f=$(grep -m1 "/$v\$" /etc/shells 2>/dev/null)
			[[ -n $f ]] || f=$(command -v "$v")
			if [[ -n $f ]]; then
				root_accoda "shell di accesso: $v (dal prossimo accesso)" usermod -s "$f" "$UTENTE"
			else
				manuale "La shell $v non è installata: installala e impostala con chsh."
			fi
			;;
		servizio:*) root_accoda "servizio ${id#servizio:}" systemctl enable --now "${id#servizio:}" ;;
		etc:*)
			f=${id#etc:}
			if [[ -f $E/etc/${f#/} ]]; then
				root_accoda_sh "$f" "[ -e $(q "$f") ] && cp -p $(q "$f") $(q "$f.prima-della-migrazione-$ORA"); install -D -m \$(stat -c %a $(q "$E/etc/${f#/}")) $(q "$E/etc/${f#/}") $(q "$f")"
			fi
			;;
		hosts)
			riga=$(grep -vE '^[[:space:]]*(#|$)|localhost|ip6-' "$E/hosts.txt" | grep -vxFf /etc/hosts)
			[[ -n $riga ]] && root_accoda_sh "righe personali di /etc/hosts" "printf '%s\n' $(q "# Migrazione Linux $ORA") $(while IFS= read -r v; do q "$v"; printf ' '; done <<<"$riga") >>/etc/hosts"
			;;
		environment)
			riga=$(grep -vE '^[[:space:]]*(#|$)' "$E/environment.txt" | grep -vxFf /etc/environment 2>/dev/null)
			[[ -n $riga ]] && root_accoda_sh "variabili di /etc/environment" "printf '%s\n' $(while IFS= read -r v; do q "$v"; printf ' '; done <<<"$riga") >>/etc/environment"
			;;
		hostname:*) root_accoda "nome del computer: ${id#hostname:}" hostnamectl set-hostname "${id#hostname:}" ;;
		fuso:*) root_accoda "fuso orario: ${id#fuso:}" timedatectl set-timezone "${id#fuso:}" ;;
		rtc) root_accoda "orologio hardware in ora locale" timedatectl set-local-rtc 1 ;;
		lingua:*) root_accoda "lingua del sistema: ${id#lingua:}" localectl set-locale "LANG=${id#lingua:}" ;;
		tastiera:*) root_accoda "tastiera della console: ${id#tastiera:}" localectl set-keymap "${id#tastiera:}" ;;
		subuid)
			inizio=$(awk -F: '{ e = $2 + $3; if (e > m) m = e } END { print (m > 100000 ? m : 100000) }' /etc/subuid 2>/dev/null)
			inizio=${inizio:-100000}
			root_accoda "intervalli di utenti per i container" usermod --add-subuids "$inizio-$((inizio + 65535))" --add-subgids "$inizio-$((inizio + 65535))" "$UTENTE"
			;;
		esac
	done < <(voci_di sistema)
	# File protetti di /etc presi dall'archivio dei dati di sistema.
	while IFS= read -r id; do
		[[ $id == etcprot:* ]] || continue
		f=${id#etcprot:}
		prepara_stage_rete || break
		[[ -f $RETE_STAGE/${f#/} ]] &&
			root_accoda_sh "$f" "[ -e $(q "$f") ] && cp -p $(q "$f") $(q "$f.prima-della-migrazione-$ORA"); install -D -m 600 $(q "$RETE_STAGE/${f#/}") $(q "$f")"
	done < <(voci_di sistema)
}

passo_sistema_utente() {
	local u attivati=() assenti=()
	cat_sel sistema || return 0
	if [[ -s $BK/elenchi/systemd-utente.txt ]]; then
		((SIMULA)) || systemctl --user daemon-reload 2>/dev/null
		while IFS= read -r u; do
			[[ -n $u ]] || continue
			[[ $u =~ ^(pipewire|wireplumber|pulseaudio|dbus|systemd-|xdg-|grub-|p11-kit|gpg-agent|dirmngr|ssh-agent|gnome-keyring|at-spi|obex|plasma-|kde|migrazione-linux) ]] && continue
			systemctl --user is-enabled -q "$u" 2>/dev/null && continue
			if ! systemctl --user cat "$u" >/dev/null 2>&1; then
				assenti+=("$u")
				continue
			fi
			run systemctl --user enable "$u" && attivati+=("$u")
		done <"$BK/elenchi/systemd-utente.txt"
		((${#attivati[@]})) && fatto "servizi utente riattivati: ${attivati[*]}"
		((${#assenti[@]})) && log "  servizi utente del vecchio sistema che qui non esistono: ${assenti[*]}"
	fi
	if sel sistema crontab; then
		if ! command -v crontab >/dev/null; then
			manuale "Sul vecchio sistema avevi attività pianificate (crontab): installa cronie e ripristinale da elenchi/crontab.txt."
		elif [[ -z $(crontab -l 2>/dev/null) ]]; then
			run crontab "$BK/elenchi/crontab.txt" && fatto "attività pianificate (crontab)"
		else
			manuale "Qui hai già un crontab: confrontalo con elenchi/crontab.txt della copia."
		fi
	fi
}

controlla_local_bin() {
	local f prima interp rotti=()
	((SIMULA)) && return 0
	for f in "$HOME"/.local/bin/*; do
		if [[ -L $f && ! -e $f ]]; then
			rotti+=("${f##*/}")
			continue
		fi
		[[ -f $f && -x $f ]] || continue
		IFS= read -r prima <"$f" 2>/dev/null || continue
		[[ $prima == '#!'* ]] || continue
		interp=${prima#\#!}
		interp=${interp# }
		interp=${interp%% *}
		[[ $interp == */env ]] && continue
		[[ -x $interp ]] || rotti+=("${f##*/}")
	done
	((${#rotti[@]})) && avviso "in ~/.local/bin questi comandi puntano a un interprete o a un file che qui non c'è: ${rotti[*]}. Reinstallali (per esempio con pipx o uv)."
}

esegui_ripristino() {
	local c
	apri_copia "$P_DA" || return 1
	((P_ANTEPRIMA)) && SIMULA=1
	if { cat_sel segreti && [[ -f $BK/segreti.tar.gpg ]]; } || { cat_sel rete && [[ -f $BK/rete.tar.gpg ]]; }; then
		[[ -n $PASSWORD ]] || PASSWORD=${MIGR_PASSWORD:-}
		if command -v gpg >/dev/null; then
			gpg_home
			if ! chiedi_password_ripristino; then
				avviso "password della copia mancante o errata: chiavi e dati di rete verranno saltati"
				PASSWORD=""
			fi
		fi
	fi
	[[ -f $TMPD/inventario ]] || inventario_ripristino >"$TMPD/inventario" 2>/dev/null
	prepara_root
	if ((!SIMULA && !SI)); then
		local riep=""
		for c in "${ORDINE_RIPRISTINO[@]}"; do cat_sel "$c" && riep+="  • $(nome_breve "$c")"$'\n'; done
		ui_sino "Ripristino su $DISTRO_NOME:
$riep
I file sostituiti finiscono in $PRECEDENTI.
$([[ ${XDG_CURRENT_DESKTOP:-} == *KDE* ]] && cat_sel config && echo 'Durante la copia chiudo il pannello di Plasma: alla fine conviene riavviare.')

Chiudi i programmi aperti e premi Sì per iniziare." s || return 1
	fi
	((SIMULA)) || chiudi_app_aperte || return 1

	passo_installazioni
	cat_sel config && passo_config
	cat_sel shell && passo_shell
	if cat_sel flatpak; then mapfile -t _r < <(voci_di flatpak | sed 's|^|.var/app/|; s|^\.var/app/\.var/app/|.var/app/|') && ((${#_r[@]})) && ripristina_categoria flatpak "${_r[@]}"; fi
	cat_sel segreti && passo_segreti
	if cat_sel giochi; then mapfile -t _r < <(voci_di giochi) && ((${#_r[@]})) && ripristina_categoria giochi "${_r[@]}"; fi
	if cat_sel steamgiochi; then mapfile -t _r < <(voci_di steamgiochi) && ((${#_r[@]})) && ripristina_categoria steamgiochi "${_r[@]}"; fi
	if cat_sel cartelle; then mapfile -t _r < <(radici_cartelle_scelte) && ((${#_r[@]})) && ripristina_categoria cartelle "${_r[@]}"; fi
	passo_percorsi
	passo_profili
	passo_brew
	passo_strumenti
	passo_distrobox
	passo_voci_orfane
	passo_sfondi
	passo_temi
	cat_sel config && controlla_local_bin
	if cat_sel sistema || cat_sel rete || cat_sel flatpakapp; then
		titolo "Impostazioni di sistema"
		accoda_rete
		accoda_override_sistema
		accoda_sistema
		root_esegui "Impostazioni di sistema"
	fi
	passo_sistema_utente
	if ((!SIMULA)); then
		cat_sel config && manuale "Esci e rientra (o riavvia) per vedere desktop e impostazioni ripristinati."
		cat_sel segreti && manuale "Al primo accesso usa la stessa password del vecchio sistema, così il portachiavi si sblocca da solo e i browser ritrovano password e accessi."
	fi
	resoconto ripristino
	((RIAVVIO_CONSIGLIATO && !SIMULA)) && proto "RIAVVIO"
	fine_ripristino
}

fine_ripristino() {
	((SIMULA)) && return 0
	if ((RIAVVIO_CONSIGLIATO && !SI && !PROTOCOLLO)); then
		if ui_sino "Per applicare tutto (desktop, portachiavi, gruppi) conviene riavviare adesso. Riavvio?" s; then
			PLASMA_FERMATO=0
			systemctl reboot
			return 0
		fi
	fi
	riavvia_plasma
}

# ------------------------------------------------------------- resoconto

resoconto() {
	local f=$STATE_DIR/resoconto-$ORA.txt x
	{
		if [[ $1 == esportazione ]]; then
			printf 'Migrazione Linux: copia completata (%s)\n' "$(date '+%d/%m/%Y %H:%M')"
			printf 'Copia in: %s\n' "$BK"
		else
			if ((SIMULA)); then
				printf 'Migrazione Linux: anteprima del ripristino (niente è stato modificato)\n'
			else
				printf 'Migrazione Linux: ripristino completato (%s)\n' "$(date '+%d/%m/%Y %H:%M')"
			fi
			printf 'Da: %s (%s), copia del %s\nSu: %s\n' "$SRC_NOME" "$SRC_HOST" "$DATA" "$DISTRO_NOME"
		fi
		echo
		if ((${#R_OK[@]})); then
			if ((SIMULA)); then echo "Nel ripristino vero farei:"; else echo "Fatto:"; fi
			for x in "${R_OK[@]}"; do printf '  • %s\n' "$x"; done
			echo
		fi
		if ((${#R_AVVISI[@]})); then
			echo "Da controllare:"
			for x in "${R_AVVISI[@]}"; do printf '  • %s\n' "$x"; done
			echo
		fi
		if ((${#R_MANUALE[@]})); then
			echo "Da fare a mano:"
			for x in "${R_MANUALE[@]}"; do printf '  • %s\n' "$x"; done
			echo
		fi
		if [[ $1 == ripristino && -d $PRECEDENTI ]]; then
			printf 'I file sostituiti sono salvati in %s\n' "$PRECEDENTI"
		fi
		printf 'Registro completo: %s\n' "$LOG"
	} >"$f"
	log ""
	log "$(cat "$f")"
	proto "RESOCONTO $f"
	if ((AUTO)); then
		if ((${#R_AVVISI[@]})); then
			notifica "Copia aggiornata con avvisi" "Dettagli in $f"
		else
			notifica "Copia aggiornata" "$BK"
		fi
		return 0
	fi
	((PROTOCOLLO)) || ui_testo "$TITOLO" "$f"
}

# ------------------------------------------------------------- flussi con le finestre semplici

# Mostra le categorie e, per quelle con più voci, le singole voci; scrive il piano.
scegli_dal_inventario() { # inventario piano testo
	local inv=$1 out=$2 testo=$3 tipo a b c d e p items=() scelte=() cat_scelte voci=()
	local -A etichetta=() conta=()
	while IFS=$'\t' read -r tipo a b c d e p _; do
		[[ $tipo == V && $e != -1 ]] && conta[$a]=$((${conta[$a]:-0} + 1))
	done <"$inv"
	while IFS=$'\t' read -r tipo a b c d e p _; do
		[[ $tipo == C && ${conta[$a]:-0} -gt 0 ]] && items+=("$a" "$b" "$([[ $c == 1 ]] && echo on || echo off)")
	done <"$inv"
	cat_scelte=$(ui_lista "$testo" "${items[@]}") || return 1
	[[ -n $cat_scelte ]] && mapfile -t scelte <<<"$cat_scelte"
	for a in "${scelte[@]}"; do printf 'categoria\t%s\n' "$a"; done >>"$out"
	for a in "${scelte[@]}"; do
		voci=()
		while IFS=$'\t' read -r tipo c b d e p _; do
			[[ $tipo == V && $c == "$a" && $p != -1 ]] || continue
			[[ $e =~ ^[0-9]+$ && $e != 0 ]] && d="$d ($(umano "$e"))"
			voci+=("$b" "$d" "$([[ $p == 1 ]] && echo on || echo off)")
		done <"$inv"
		((${#voci[@]})) || continue
		if ((${conta[$a]:-0} > 1)) && ((!SI)); then
			b=$(ui_lista "${CAT_NOME[$a]}: cosa includo?" "${voci[@]}") || return 1
		else
			b=$(SI=1 ui_lista "" "${voci[@]}")
		fi
		while ((${#voci[@]})); do
			if in_righe "${voci[0]}" "$b"; then printf 'voce\t%s\t%s\n' "$a" "${voci[0]}"; else printf 'escluso\t%s\t%s\n' "$a" "${voci[0]}"; fi
			voci=("${voci[@]:3}")
		done >>"$out"
	done
}

flusso_esporta() {
	local dest=$ARG_DEST piano=$TMPD/piano
	carica_scelte
	if [[ -n $ARG_PIANO ]]; then
		leggi_piano "$ARG_PIANO"
	elif ((AUTO)); then
		[[ -n $S_DEST && -f $SCELTE ]] || { log "Copia automatica non configurata: apri il programma e scegli Copia automatica."; return 1; }
		if [[ ! -d $S_DEST || $(findmnt -no TARGET -T "$S_DEST" 2>/dev/null) != "$S_DEST_MONTAGGIO" ]]; then
			log "Il disco di $S_DEST non è collegato: copia rimandata."
			notifica "Copia rimandata" "Il disco di destinazione ($S_DEST) non è collegato."
			return 0
		fi
		inventario_esportazione 0 >"$TMPD/inventario"
		piano_predefinito "$TMPD/inventario" "$piano" "$SCELTE"
		printf 'dest\t%s\n' "$S_DEST" >>"$piano"
		leggi_piano "$piano"
		P_SEGRETI=$S_SEGRETI_AUTO
	else
		if [[ -z $dest ]]; then
			((SI)) && { errore "Indica la destinazione con --dest"; return 1; }
			dest=$(ui_cartella "Dove salvo la copia? (verrà creata la cartella migrazione-linux-$HOST)" "$(cartella_iniziale)") || return 1
		fi
		prepara_destinazione "$dest" || return 1
		if ((!SI)) && [[ -n $(disco_di "$HOME") && $(disco_di "$P_DEST") == "$(disco_di "$HOME")" ]]; then
			ui_sino "Attenzione: la destinazione è sullo stesso disco fisico della home. Se reinstalli formattando questo disco, perdi anche la copia.

Continuo comunque?" n || return 1
		fi
		log "Analizzo la home (può richiedere qualche minuto)..."
		inventario_esportazione 1 >"$TMPD/inventario"
		if ((SI)); then
			piano_predefinito "$TMPD/inventario" "$piano" "$SCELTE"
		else
			: >"$piano"
			scegli_dal_inventario "$TMPD/inventario" "$piano" "Cosa salvo? L'elenco di app, pacchetti, container e impostazioni di sistema viene salvato sempre.
Destinazione: $BK" || return 1
		fi
		printf 'dest\t%s\n' "$P_DEST" >>"$piano"
		leggi_piano "$piano"
	fi
	[[ -f $TMPD/inventario ]] || inventario_esportazione 0 >"$TMPD/inventario"
	esegui_esportazione
}

flusso_ripristina() {
	local da=$ARG_DA piano=$TMPD/piano
	if [[ -n $ARG_PIANO ]]; then
		leggi_piano "$ARG_PIANO"
		[[ -n $da ]] && P_DA=$da
		((SIMULA)) && P_ANTEPRIMA=1
		esegui_ripristino
		return
	fi
	if [[ -z $da ]]; then
		if [[ -f $SCRIPT_DIR/manifest.env ]] && ui_sino "Uso la copia che si trova qui?
$SCRIPT_DIR" s; then
			da=$SCRIPT_DIR
		else
			((SI)) && { errore "Indica la copia con --da"; return 1; }
			da=$(ui_cartella "Scegli la cartella della copia (migrazione-linux-...)" "$(cartella_iniziale)") || return 1
		fi
	fi
	apri_copia "$da" || return 1
	P_DA=$BK
	if copia_cifrata >/dev/null && command -v gpg >/dev/null; then
		gpg_home
		chiedi_password_ripristino || avviso "password non inserita: chiavi e dati di rete verranno saltati"
	fi
	log "Controllo cosa si può ripristinare (può richiedere qualche minuto)..."
	inventario_ripristino >"$TMPD/inventario"
	if ((SI)); then
		piano_predefinito "$TMPD/inventario" "$piano"
	else
		: >"$piano"
		scegli_dal_inventario "$TMPD/inventario" "$piano" "Copia di $SRC_HOST ($SRC_NOME), aggiornata il $DATA.
Questo sistema: $DISTRO_NOME.$( ((SIMULA)) && printf '\nANTEPRIMA: niente verrà modificato.')

Cosa ripristino?" || return 1
	fi
	printf 'da\t%s\n' "$BK" >>"$piano"
	leggi_piano "$piano"
	((SIMULA)) && P_ANTEPRIMA=1
	esegui_ripristino
}

# ------------------------------------------------------------- copia automatica

stato_pianifica() {
	carica_scelte
	rec I attiva "$(systemctl --user is-enabled -q migrazione-linux.timer 2>/dev/null && echo 1 || echo 0)"
	rec I dest "$S_DEST"
	rec I ultima "$(cat "$STATE_DIR/ultima-copia" 2>/dev/null)"
	rec I frequenza "$S_FREQUENZA"
	rec I segreti "$S_SEGRETI_AUTO"
	rec I configurata "$([[ -f $SCELTE ]] && echo 1 || echo 0)"
}

attiva_pianifica() { # frequenza segreti
	local dir=${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user bin=$HOME/.local/bin/migrazione-linux.sh t
	carica_scelte
	[[ -f $SCELTE ]] || { errore "Fai prima una copia o scegli cosa salvare."; return 1; }
	S_FREQUENZA=${1:-$S_FREQUENZA}
	S_SEGRETI_AUTO=${2:-$S_SEGRETI_AUTO}
	t=$TMPD/scelte
	awk -F'\t' -v f="$S_FREQUENZA" -v s="$S_SEGRETI_AUTO" '$1 == "frequenza" { print "frequenza\t" f; next } $1 == "segreti_auto" { print "segreti_auto\t" s; next } { print }' "$SCELTE" >"$t" && cp "$t" "$SCELTE"
	mkdir -p "$HOME/.local/bin" "$dir"
	[[ $SCRIPT == "$bin" ]] || install -m 755 "$SCRIPT" "$bin"
	cat >"$dir/migrazione-linux.service" <<'EOF'
[Unit]
Description=Migrazione Linux: aggiornamento della copia

[Service]
Type=oneshot
ExecStart=%h/.local/bin/migrazione-linux.sh esporta --auto
Nice=10
IOSchedulingClass=idle
EOF
	cat >"$dir/migrazione-linux.timer" <<EOF
[Unit]
Description=Migrazione Linux: copia periodica

[Timer]
OnCalendar=$S_FREQUENZA
Persistent=true
RandomizedDelaySec=1h

[Install]
WantedBy=timers.target
EOF
	systemctl --user daemon-reload
	if systemctl --user enable --now migrazione-linux.timer; then
		fatto "copia automatica attiva ($S_FREQUENZA)"
	else
		errore "Non sono riuscito ad attivare il timer di systemd."
		return 1
	fi
}

disattiva_pianifica() {
	systemctl --user disable --now migrazione-linux.timer 2>/dev/null
	fatto "copia automatica disattivata"
}

pianifica() {
	local s
	carica_scelte
	if systemctl --user is-enabled -q migrazione-linux.timer 2>/dev/null; then
		s=$(ui_menu "La copia automatica è attiva.
Destinazione: $S_DEST
Ultima copia: $(cat "$STATE_DIR/ultima-copia" 2>/dev/null || echo mai)" \
			ora "Aggiorna la copia adesso" \
			modifica "Cambia destinazione o contenuto" \
			disattiva "Disattiva la copia automatica") || return 0
		case $s in
		disattiva)
			disattiva_pianifica
			ui_info "Copia automatica disattivata."
			return 0
			;;
		ora)
			ARG_DEST=$S_DEST
			flusso_esporta
			return
			;;
		esac
	fi
	ui_info "Prima fai una copia normale: scegli destinazione e contenuto. Poi la copia verrà aggiornata da sola ogni settimana, se il disco è collegato (copiando solo le differenze)."
	flusso_esporta || return 1
	if ui_sino "Nelle copie automatiche nessuno può digitare la password per cifrare chiavi e dati di rete.

Sì: li escludo dalle copie automatiche (resta valida la copia fatta a mano).
No: li salvo senza cifratura." s; then
		attiva_pianifica weekly salta
	else
		attiva_pianifica weekly in_chiaro
	fi
	ui_info "Copia automatica attiva: ogni settimana, in $S_DEST."
}

installa_menu() {
	local dir=${XDG_DATA_HOME:-$HOME/.local/share} bin=$HOME/.local/bin/migrazione-linux.sh
	mkdir -p "$HOME/.local/bin" "$dir/applications"
	[[ $SCRIPT == "$bin" ]] || install -m 755 "$SCRIPT" "$bin"
	cat >"$dir/applications/migrazione-linux.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Migrazione Linux
GenericName=Copia e ripristino del sistema
Comment=Salva app, impostazioni e dati e ripristinali su un'altra distribuzione
Exec=bash $bin
Icon=drive-harddisk
Terminal=false
Categories=System;Utility;
Keywords=backup;migrazione;ripristino;copia;
EOF
	command -v update-desktop-database >/dev/null && update-desktop-database "$dir/applications" 2>/dev/null
	fatto "programma aggiunto al menu (si avvia da $bin)"
}

# ------------------------------------------------------------- interfaccia completa

python_gui() {
	local py
	for py in "$DATA_DIR/venv/bin/python3" python3; do
		command -v "$py" >/dev/null 2>&1 || [[ -x $py ]] || continue
		"$py" -c 'import PySide6.QtWidgets' >/dev/null 2>&1 && { printf '%s\n' "$py"; return 0; }
	done
	return 1
}

ruote_disponibili() {
	local d
	for d in "$SCRIPT_DIR/programma/ruote" "$DATA_DIR/ruote"; do
		compgen -G "$d/PySide6_Essentials-*.whl" >/dev/null || compgen -G "$d/pyside6_essentials-*.whl" >/dev/null || continue
		printf '%s\n' "$d"
		return 0
	done
	return 1
}

installa_pyside() {
	local ruote py
	mkdir -p "$DATA_DIR/ruote"
	rm -rf -- "$DATA_DIR/venv"
	if ruote=$(ruote_disponibili); then
		[[ $ruote != "$DATA_DIR/ruote" ]] && cp -u -- "$ruote"/*.whl "$DATA_DIR/ruote/"
		if python3 -m venv "$DATA_DIR/venv" >>"$LOG" 2>&1 &&
			"$DATA_DIR/venv/bin/python3" -m pip install -q --no-index --find-links "$DATA_DIR/ruote" PySide6-Essentials >>"$LOG" 2>&1; then
			return 0
		fi
	fi
	if python3 -m venv "$DATA_DIR/venv" >>"$LOG" 2>&1; then
		py=$DATA_DIR/venv/bin/python3
		if "$py" -m pip download -q -d "$DATA_DIR/ruote" PySide6-Essentials >>"$LOG" 2>&1 &&
			"$py" -m pip install -q --no-index --find-links "$DATA_DIR/ruote" PySide6-Essentials >>"$LOG" 2>&1; then
			return 0
		fi
	fi
	if command -v uv >/dev/null; then
		rm -rf -- "$DATA_DIR/venv"
		if uv venv -q --python 3.12 "$DATA_DIR/venv" >>"$LOG" 2>&1 &&
			uv pip install -q --python "$DATA_DIR/venv/bin/python3" PySide6-Essentials >>"$LOG" 2>&1; then
			return 0
		fi
	fi
	return 1
}

avvia_gui() {
	local py gui=$DATA_DIR/gui-$VERSIONE.py
	py=$(python_gui) || return 1
	mkdir -p "$DATA_DIR"
	scrivi_gui "$gui.nuovo" && mv -f -- "$gui.nuovo" "$gui"
	exec "$py" "$gui" --motore "$SCRIPT"
}

proponi_gui() {
	local f
	[[ -n ${DISPLAY:-}${WAYLAND_DISPLAY:-} ]] || return 1
	python_gui >/dev/null && avvia_gui
	command -v python3 >/dev/null || return 1
	[[ -f $CONF_DIR/gui-rifiutata ]] && return 1
	scegli_ui
	if ruote_disponibili >/dev/null; then
		ui_sino "Preparo l'interfaccia completa di Migrazione Linux? Uso PySide6 salvato nella copia, senza scaricare nulla." s || return 1
	else
		if ! ui_sino "L'interfaccia completa di Migrazione Linux usa PySide6 (circa 80 MB, scaricato una volta da PyPI in ~/.local/share/migrazione-linux).

Lo scarico adesso? Con No uso le finestre semplici." s; then
			mkdir -p "$CONF_DIR"
			: >"$CONF_DIR/gui-rifiutata"
			return 1
		fi
	fi
	LOG=$STATE_DIR/installazione-pyside.log
	mkdir -p "$STATE_DIR"
	: >"$LOG"
	if [[ $UI == zenity ]]; then
		installa_pyside | zenity --progress --pulsate --auto-close --no-cancel --title="$TITOLO" --text="Preparo l'interfaccia completa..." 2>/dev/null
	else
		[[ $UI == kdialog ]] && kdialog --title "$TITOLO" --passivepopup "Preparo l'interfaccia completa, attendi qualche istante..." 20 2>/dev/null &
		[[ $UI == tty ]] && log "Scarico PySide6..."
		installa_pyside
	fi
	f=$DATA_DIR/venv/bin/python3
	if [[ -x $f ]] && "$f" -c 'import PySide6.QtWidgets' >/dev/null 2>&1; then
		avvia_gui
	fi
	ui_errore "Non sono riuscito a preparare l'interfaccia completa (dettagli in $LOG). Uso le finestre semplici."
	return 1
}

# ------------------------------------------------------------- avvio

aiuto() {
	sed -n '3,33p' "$SCRIPT" | sed 's/^# \{0,1\}//'
}

analizza_argomenti() {
	while (($#)); do
		case $1 in
		esporta | export) AZIONE=esporta ;;
		ripristina | restore) AZIONE=ripristina ;;
		anteprima) AZIONE=anteprima ;;
		pianifica) AZIONE=pianifica ;;
		installa) AZIONE=installa ;;
		_*) AZIONE=$1 ;;
		--dest) ARG_DEST=${2:-}; shift ;;
		--da) ARG_DA=${2:-}; shift ;;
		--piano) ARG_PIANO=${2:-}; shift ;;
		--si) SI=1 ;;
		--semplice) SEMPLICE=1 ;;
		--auto)
			AUTO=1
			SI=1
			;;
		-h | --help | aiuto)
			aiuto
			exit 0
			;;
		*)
			ARGS_EXTRA+=("$1")
			;;
		esac
		shift
	done
}

# Comandi usati dall'interfaccia completa: non aprono finestre.
comando_interno() {
	SI=1
	case $AZIONE in
	_info)
		rec I versione "$VERSIONE"
		rec I host "$HOST"
		rec I utente "$UTENTE"
		rec I distro "$DISTRO_NOME"
		rec I desktop "${DESKTOP:-}"
		rec I versione_desktop "$(versione_desktop)"
		rec I pacchetti "$PKG"
		rec I atomico "$ATOMICO"
		rec I home "$HOME"
		rec I script "$SCRIPT"
		rec I nel_menu "$([[ -f ${XDG_DATA_HOME:-$HOME/.local/share}/applications/migrazione-linux.desktop ]] && echo 1 || echo 0)"
		stato_pianifica
		;;
	_destinazioni) inv_destinazioni ;;
	_copie) copie_trovate ;;
	_inventario-esporta) inventario_esportazione 1 ;;
	_inventario-ripristino)
		apri_copia "$ARG_DA" || return 1
		inventario_ripristino
		;;
	_verifica-password)
		apri_copia "$ARG_DA" >/dev/null || return 1
		IFS= read -r PASSWORD || return 1
		gpg_home
		verifica_password "$(copia_cifrata)"
		;;
	_esegui)
		[[ -n $ARG_PIANO ]] || return 2
		[[ -n ${MIGR_PASSWORD_STDIN:-} ]] && { IFS= read -r PASSWORD || true; }
		gpg_home
		leggi_piano "$ARG_PIANO"
		case $P_AZIONE in
		esporta)
			carica_scelte
			[[ -n $P_SEGRETI ]] || P_SEGRETI=salta
			if [[ -n ${MIGR_INVENTARIO:-} && -f $MIGR_INVENTARIO ]]; then
				cp -f -- "$MIGR_INVENTARIO" "$TMPD/inventario"
			else
				inventario_esportazione 0 >"$TMPD/inventario"
			fi
			esegui_esportazione
			;;
		ripristina)
			[[ -n ${MIGR_INVENTARIO:-} && -f $MIGR_INVENTARIO ]] && cp -f "$MIGR_INVENTARIO" "$TMPD/inventario"
			esegui_ripristino
			;;
		*) return 2 ;;
		esac
		;;
	_salva-scelte)
		leggi_piano "$ARG_PIANO"
		carica_scelte
		salva_scelte
		;;
	_pianifica-stato) stato_pianifica ;;
	_pianifica-attiva) attiva_pianifica "${ARGS_EXTRA[0]:-weekly}" "${ARGS_EXTRA[1]:-salta}" ;;
	_pianifica-disattiva) disattiva_pianifica ;;
	_pianifica-ora) systemctl --user start --no-block migrazione-linux.service ;;
	_installa-menu) installa_menu ;;
	_prepara-interfaccia)
		LOG=$STATE_DIR/installazione-pyside.log
		: >"$LOG"
		installa_pyside && python_gui
		;;
	_askpass)
		scegli_ui
		SI=0
		ui_password "${ARGS_EXTRA[0]:-Password di amministratore}"
		;;
	*) return 2 ;;
	esac
}

menu_principale() {
	local s
	s=$(ui_menu "Cosa vuoi fare?
Sistema attuale: $DISTRO_NOME" \
		esporta "Salva o aggiorna la copia di questo sistema" \
		ripristina "Ripristina una copia su questo sistema" \
		anteprima "Anteprima del ripristino (non modifica nulla)" \
		pianifica "Copia automatica ogni settimana" \
		installa "Aggiungi il programma al menu delle applicazioni") || return 0
	case $s in
	esporta) flusso_esporta ;;
	ripristina) flusso_ripristina ;;
	anteprima)
		SIMULA=1
		flusso_ripristina
		;;
	pianifica) pianifica ;;
	installa)
		installa_menu
		ui_info "Migrazione Linux è nel menu delle applicazioni."
		;;
	esac
}

main() {
	local rc=0
	ARGS_EXTRA=()
	analizza_argomenti "$@"
	if [[ -f /.flatpak-info ]] && command -v flatpak-spawn >/dev/null; then
		# Dentro un'app Flatpak (per esempio il terminale di un editor): il
		# programma deve girare sul sistema vero, con le sue variabili.
		local inoltra=() v
		for v in "${!MIGR_@}"; do inoltra+=("--env=$v=${!v}"); done
		exec flatpak-spawn --host "${inoltra[@]}" bash "$SCRIPT" "$@"
	fi
	if ((EUID == 0)); then
		echo "Esegui Migrazione Linux come utente normale, non come root." >&2
		exit 1
	fi
	mkdir -p "$STATE_DIR"
	if [[ $AZIONE == _esegui && -z ${MIGR_BLOCCO:-} ]] && command -v flock >/dev/null; then
		MIGR_BLOCCO=1 flock -n -o -E 75 "$STATE_DIR/blocco" bash "$SCRIPT" "$@"
		rc=$?
		((rc == 75)) && { printf '@@ERRORE Migrazione Linux è già in esecuzione (forse la copia automatica).\n'; }
		exit "$rc"
	fi
	if [[ $AZIONE == _* ]]; then
		TMPD=$(mktemp -d "${TMPDIR:-/tmp}/migrazione.XXXXXX") || exit 1
		trap pulizia EXIT
		trap 'exit 130' INT TERM
		if [[ $AZIONE == _esegui ]]; then
			LOG=$STATE_DIR/migrazione-$ORA.log
			: >"$LOG"
		fi
		rileva_sistema
		comando_interno
		return
	fi
	if [[ $AZIONE == menu ]] && ((!SEMPLICE && !SI)); then
		proponi_gui
	fi
	((AUTO)) || apri_in_terminale "$@"
	scegli_ui
	if [[ $UI == tty && ! -t 0 ]] && ((!SI)); then
		echo "Serve un terminale o un desktop grafico." >&2
		exit 1
	fi
	if [[ -z ${MIGR_BLOCCO:-} ]] && command -v flock >/dev/null; then
		MIGR_BLOCCO=1 flock -n -o -E 75 "$STATE_DIR/blocco" bash "$SCRIPT" "$@"
		rc=$?
		if ((rc == 75)); then
			errore "Migrazione Linux è già in esecuzione."
			if [[ -n ${MIGR_NEL_TERMINALE:-} ]]; then
				printf '\nPremi Invio per chiudere questa finestra. ' >&2
				read -r _
			fi
		fi
		exit "$rc"
	fi
	TMPD=$(mktemp -d "${TMPDIR:-/tmp}/migrazione.XXXXXX") || exit 1
	trap pulizia EXIT
	trap 'exit 130' INT TERM
	LOG=$STATE_DIR/migrazione-$ORA.log
	: >"$LOG"
	rileva_sistema
	gpg_home
	log "$TITOLO $VERSIONE, $(date '+%d/%m/%Y %H:%M'), $DISTRO_NOME ($PKG)"
	case $AZIONE in
	menu) menu_principale ;;
	esporta) flusso_esporta ;;
	ripristina) flusso_ripristina ;;
	anteprima)
		SIMULA=1
		flusso_ripristina
		;;
	pianifica) pianifica ;;
	installa) installa_menu ;;
	esac
	rc=$?
	if [[ -n ${MIGR_NEL_TERMINALE:-} ]]; then
		printf '\nPremi Invio per chiudere questa finestra. ' >&2
		read -r _
	fi
	return "$rc"
}

# Interfaccia completa (PySide6): scritta in ~/.local/share/migrazione-linux
# all'avvio e avviata con lo script come motore.
scrivi_gui() {
	cat >"$1" <<'MIGRAZIONE_GUI_FINE'
#!/usr/bin/env python3
# Migrazione Linux: interfaccia completa (PySide6).
# Questo file viene scritto da migrazione-linux.sh, che fa anche da motore:
# l'interfaccia chiede l'inventario, mostra le scelte e fa eseguire il piano.

import atexit
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading

from PySide6.QtCore import QObject, QPointF, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QFont, QGuiApplication, QIcon, QPainter, QPalette, QPen, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
    QStyle,
    QTextBrowser,
    QTreeWidget,
    QTreeWidgetItem,
    QTreeWidgetItemIterator,
    QVBoxLayout,
    QWidget,
)

MOTORE = ""
TITOLO = "Migrazione Linux"
_TEMP = []


def cartella_temporanea():
    """Una sola cartella temporanea per sessione, cancellata alla chiusura."""
    if not _TEMP:
        _TEMP.append(tempfile.mkdtemp(prefix="migrazione-gui-"))
        atexit.register(shutil.rmtree, _TEMP[0], True)
    return tempfile.mkdtemp(dir=_TEMP[0])

FREQUENZE = [("daily", "Ogni giorno"), ("weekly", "Ogni settimana"), ("monthly", "Ogni mese")]


def umano(n):
    try:
        n = float(n)
    except (TypeError, ValueError):
        return ""
    if n <= 0:
        return ""
    for unita in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unita == "TB":
            testo = f"{n:.0f} {unita}" if unita == "B" else f"{n:.1f} {unita}"
            return testo.replace(".", ",")
        n /= 1024
    return ""


def campi(riga):
    return ["" if x == "-" else x for x in riga.split("\t")]


def modo_per_fs(fs):
    if fs in ("vfat", "msdos", "fat"):
        return "fat"
    if fs in ("ext2", "ext3", "ext4", "btrfs", "xfs", "f2fs", "bcachefs", "zfs", "jfs",
              "reiserfs", "nilfs2", "nfs", "nfs4", "tmpfs", "overlay"):
        return "specchio"
    return "archivio"


def info_cartella(percorso):
    """Filesystem e spazio libero di una cartella."""
    try:
        fs = subprocess.run(["findmnt", "-no", "FSTYPE", "-T", percorso], capture_output=True,
                            text=True, timeout=10).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        fs = ""
    try:
        st = os.statvfs(percorso)
        libero, totale = st.f_bavail * st.f_frsize, st.f_blocks * st.f_frsize
    except OSError:
        libero = totale = 0
    return fs, libero, totale


# ------------------------------------------------------------------ motore

class Comando(QObject):
    """Esegue il motore e ne inoltra l'output riga per riga."""

    riga = Signal(str)
    finito = Signal(int)

    def __init__(self, argomenti, ingresso=None, ambiente=None, parent=None):
        super().__init__(parent)
        self.argomenti = argomenti
        self.ingresso = ingresso
        self.ambiente = ambiente or {}
        self.proc = None
        self.righe = []

    def avvia(self):
        env = dict(os.environ)
        env.update({"MIGR_PROTOCOLLO": "1", "MIGR_UI": "nessuna"})
        env.update(self.ambiente)
        try:
            self.proc = subprocess.Popen(
                ["bash", MOTORE, *self.argomenti],
                stdin=subprocess.PIPE if self.ingresso is not None else subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env,
                cwd=os.path.expanduser("~"), start_new_session=True)
        except OSError as errore:
            self.riga.emit(f"@@ERRORE Non riesco ad avviare il motore: {errore}")
            self.finito.emit(127)
            return
        threading.Thread(target=self._leggi, daemon=True).start()

    def _leggi(self):
        if self.ingresso is not None:
            try:
                self.proc.stdin.write(self.ingresso.encode())
                self.proc.stdin.close()
            except OSError:
                pass
        for grezza in iter(self.proc.stdout.readline, b""):
            testo = grezza.decode("utf-8", "replace").rstrip("\n")
            self.righe.append(testo)
            self.riga.emit(testo)
        self.finito.emit(self.proc.wait())

    def interrompi(self):
        if self.proc and self.proc.poll() is None:
            try:
                os.killpg(self.proc.pid, signal.SIGTERM)
            except (ProcessLookupError, PermissionError):
                pass


class Stato:
    def __init__(self):
        self.info = {}
        self.azione = "esporta"
        self.dest = ""
        self.dest_fs = ""
        self.dest_libero = 0
        self.copia = ""
        self.copia_info = {}
        self.password = ""
        self.inventario = []
        self.categorie = []
        self.voci_sel = []
        self.voci_escl = []
        self.segreti = ""
        self.anteprima = False
        self.riepilogo = []


# ------------------------------------------------------------------ componenti

class Titolo(QLabel):
    def __init__(self, testo, livello=1):
        super().__init__(testo)
        f = self.font()
        f.setPointSizeF(f.pointSizeF() * (1.6 if livello == 1 else 1.15))
        f.setWeight(QFont.Weight.DemiBold)
        self.setFont(f)
        self.setWordWrap(True)


class Testo(QLabel):
    def __init__(self, testo="", secondario=True):
        super().__init__(testo)
        self.setWordWrap(True)
        self.setTextFormat(Qt.TextFormat.PlainText)
        if secondario:
            self.setProperty("ruolo", "secondario")


class Scheda(QPushButton):
    """Pulsante grande con icona, titolo e descrizione."""

    def __init__(self, icona, titolo, descrizione, riserva=QStyle.StandardPixmap.SP_DirIcon):
        super().__init__()
        self.setProperty("ruolo", "scheda")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumHeight(96)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(18, 14, 18, 14)
        lay.setSpacing(16)
        ic = QLabel()
        ic.setPixmap(QIcon.fromTheme(icona, self.style().standardIcon(riserva)).pixmap(40, 40))
        ic.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        ic.setFixedWidth(44)
        ic.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(ic)
        col = QVBoxLayout()
        col.setSpacing(4)
        self.t = Titolo(titolo, 2)
        self.d = Testo(descrizione)
        for w in (self.t, self.d):
            w.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            col.addWidget(w)
        lay.addLayout(col, 1)
        self.setAccessibleName(titolo)
        self.setAccessibleDescription(descrizione)

    def imposta_descrizione(self, testo):
        self.d.setText(testo)


class Pagina(QWidget):
    def __init__(self, finestra, titolo, sottotitolo=""):
        super().__init__()
        self.f = finestra
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(28, 22, 28, 18)
        self.lay.setSpacing(12)
        self.titolo = Titolo(titolo)
        self.lay.addWidget(self.titolo)
        self.sottotitolo = Testo(sottotitolo)
        self.lay.addWidget(self.sottotitolo)
        self.sottotitolo.setVisible(bool(sottotitolo))
        self.corpo = QVBoxLayout()
        self.corpo.setSpacing(10)
        self.lay.addLayout(self.corpo, 1)
        self.barra = QHBoxLayout()
        self.barra.setSpacing(8)
        self.lay.addLayout(self.barra)
        self.indietro = QPushButton("Indietro")
        self.indietro.clicked.connect(self.f.indietro)
        self.barra.addWidget(self.indietro)
        self.barra.addStretch(1)

    def pulsante(self, testo, azione, primario=False):
        p = QPushButton(testo)
        if primario:
            p.setProperty("ruolo", "primario")
            p.setDefault(True)
        p.clicked.connect(azione)
        self.barra.addWidget(p)
        return p

    def entra(self):
        pass


class AlberoScelte(QWidget):
    """Albero di categorie e voci con caselle, dimensioni e descrizioni."""

    cambiato = Signal()

    def __init__(self, testo_totale):
        super().__init__()
        self.testo_totale = testo_totale
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        riga = QHBoxLayout()
        self.cerca = QLineEdit()
        self.cerca.setPlaceholderText("Cerca tra le voci")
        self.cerca.setClearButtonEnabled(True)
        self.cerca.textChanged.connect(self.filtra)
        riga.addWidget(self.cerca, 1)
        b = QPushButton("Predefiniti")
        b.setToolTip("Torna alle scelte consigliate")
        b.clicked.connect(self.predefiniti)
        riga.addWidget(b)
        b = QPushButton("Tutto")
        b.clicked.connect(lambda: self.tutti(True))
        riga.addWidget(b)
        b = QPushButton("Niente")
        b.clicked.connect(lambda: self.tutti(False))
        riga.addWidget(b)
        lay.addLayout(riga)
        div = QSplitter(Qt.Orientation.Vertical)
        self.albero = QTreeWidget()
        self.albero.setColumnCount(2)
        self.albero.setHeaderLabels(["Voce", "Dimensione"])
        self.albero.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.albero.header().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.albero.header().setStretchLastSection(False)
        self.albero.setUniformRowHeights(True)
        self.albero.setAlternatingRowColors(True)
        self.albero.itemChanged.connect(self._cambiato)
        self.albero.currentItemChanged.connect(self._descrivi)
        div.addWidget(self.albero)
        self.descrizione = QTextBrowser()
        self.descrizione.setMaximumHeight(110)
        self.descrizione.setPlaceholderText("Seleziona una voce per vedere cosa contiene.")
        self.descrizione.setOpenLinks(False)
        div.addWidget(self.descrizione)
        div.setStretchFactor(0, 5)
        div.setStretchFactor(1, 1)
        lay.addWidget(div, 1)
        self.totale = QLabel()
        self.totale.setWordWrap(True)
        lay.addWidget(self.totale)
        self.categorie = {}
        self.predef = {}
        self.limite = 0
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._aggiorna)

    def pulisci(self):
        self.albero.clear()
        self.categorie = {}
        self.predef = {}
        self.descrizione.clear()
        self._aggiorna()

    def aggiungi_info(self, testo, nota=""):
        it = QTreeWidgetItem([testo, ""])
        it.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
        it.setIcon(0, self.style().standardIcon(QStyle.StandardPixmap.SP_MessageBoxInformation))
        it.setData(0, Qt.ItemDataRole.UserRole, ("info", "", "", nota or testo))
        self.albero.addTopLevelItem(it)

    def aggiungi_categoria(self, cid, nome, predef, desc):
        it = QTreeWidgetItem([nome, ""])
        f = it.font(0)
        f.setWeight(QFont.Weight.DemiBold)
        it.setFont(0, f)
        it.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
                    | Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsAutoTristate)
        it.setData(0, Qt.ItemDataRole.UserRole, ("cat", cid, "", desc))
        it.setCheckState(0, Qt.CheckState.Checked if predef == "1" else Qt.CheckState.Unchecked)
        it.setHidden(True)
        self.albero.blockSignals(True)
        self.albero.addTopLevelItem(it)
        self.albero.blockSignals(False)
        self.categorie[cid] = it
        self.predef[("cat", cid)] = predef == "1"

    def aggiungi_voce(self, cid, vid, etichetta, byte, predef, nota):
        cat = self.categorie.get(cid)
        if cat is None:
            return
        it = QTreeWidgetItem([etichetta, umano(byte)])
        it.setTextAlignment(1, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        it.setToolTip(0, nota or etichetta)
        it.setData(0, Qt.ItemDataRole.UserRole, ("voce", cid, vid, nota))
        it.setData(1, Qt.ItemDataRole.UserRole, int(byte) if str(byte).isdigit() else 0)
        self.albero.blockSignals(True)
        if predef == "-1":
            it.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
            it.setIcon(0, self.style().standardIcon(QStyle.StandardPixmap.SP_MessageBoxInformation))
            f = it.font(0)
            f.setItalic(True)
            it.setFont(0, f)
        else:
            it.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsUserCheckable)
            stato_cat = cat.checkState(0)
            acceso = predef == "1" and stato_cat != Qt.CheckState.Unchecked
            it.setCheckState(0, Qt.CheckState.Checked if acceso else Qt.CheckState.Unchecked)
            self.predef[("voce", cid, vid)] = predef == "1"
        cat.addChild(it)
        cat.setHidden(False)
        self._sistema_categoria(cat)
        self.albero.blockSignals(False)
        self._timer.start(50)

    def _sistema_categoria(self, cat):
        figli = [cat.child(i) for i in range(cat.childCount())
                 if cat.child(i).flags() & Qt.ItemFlag.ItemIsUserCheckable]
        if not figli:
            cat.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
            cat.setData(0, Qt.ItemDataRole.CheckStateRole, None)
            return
        cat.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
                     | Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsAutoTristate)
        accesi = sum(1 for x in figli if x.checkState(0) == Qt.CheckState.Checked)
        if accesi == 0:
            cat.setCheckState(0, Qt.CheckState.Unchecked)
        elif accesi == len(figli):
            cat.setCheckState(0, Qt.CheckState.Checked)
        else:
            cat.setCheckState(0, Qt.CheckState.PartiallyChecked)

    def fine_caricamento(self):
        for cat in self.categorie.values():
            if cat.childCount() == 0:
                cat.setHidden(True)
        for cat in self.categorie.values():
            if not cat.isHidden():
                cat.setExpanded(cat.childCount() <= 8)
        self._aggiorna()

    def _cambiato(self, *_):
        self._timer.start(30)

    def _aggiorna(self):
        tot, n = self.selezionato()
        testo = f"{n} voci scelte"
        if tot:
            testo += f", circa {umano(tot)}"
        if self.limite:
            testo += f". {self.testo_totale}: {umano(self.limite)}"
            if tot > self.limite:
                testo += ". Non basta: togli qualcosa o scegli un altro disco."
                self.totale.setProperty("ruolo", "errore")
            else:
                self.totale.setProperty("ruolo", "")
        self.totale.setText(testo)
        self.totale.style().unpolish(self.totale)
        self.totale.style().polish(self.totale)
        for cat in self.categorie.values():
            s = sum(cat.child(i).data(1, Qt.ItemDataRole.UserRole) or 0 for i in range(cat.childCount())
                    if cat.child(i).checkState(0) == Qt.CheckState.Checked)
            cat.setText(1, umano(s))
        self.cambiato.emit()

    def _descrivi(self, attuale, _precedente=None):
        if attuale is None:
            self.descrizione.clear()
            return
        dati = attuale.data(0, Qt.ItemDataRole.UserRole) or ("", "", "", "")
        nota = dati[3] or ""
        self.descrizione.setPlainText(attuale.text(0) + ("\n\n" + nota if nota and nota != attuale.text(0) else ""))

    def filtra(self, testo):
        testo = testo.strip().lower()
        for cat in self.categorie.values():
            visibili = 0
            for i in range(cat.childCount()):
                it = cat.child(i)
                ok = not testo or testo in it.text(0).lower() or testo in (it.toolTip(0) or "").lower()
                it.setHidden(not ok)
                visibili += ok
            cat.setHidden(cat.childCount() == 0 or (bool(testo) and visibili == 0))
            if testo and visibili:
                cat.setExpanded(True)

    def _voci(self):
        it = QTreeWidgetItemIterator(self.albero)
        while it.value():
            v = it.value()
            dati = v.data(0, Qt.ItemDataRole.UserRole)
            if dati and dati[0] == "voce" and v.flags() & Qt.ItemFlag.ItemIsUserCheckable:
                yield v, dati
            it += 1

    def tutti(self, acceso):
        self.albero.blockSignals(True)
        for v, _ in self._voci():
            v.setCheckState(0, Qt.CheckState.Checked if acceso else Qt.CheckState.Unchecked)
        for cat in self.categorie.values():
            self._sistema_categoria(cat)
        self.albero.blockSignals(False)
        self._aggiorna()

    def predefiniti(self):
        self.albero.blockSignals(True)
        for v, d in self._voci():
            acceso = self.predef.get(("voce", d[1], d[2]), False) and self.predef.get(("cat", d[1]), True)
            v.setCheckState(0, Qt.CheckState.Checked if acceso else Qt.CheckState.Unchecked)
        for cat in self.categorie.values():
            self._sistema_categoria(cat)
        self.albero.blockSignals(False)
        self._aggiorna()

    def selezionato(self):
        tot = n = 0
        for v, _ in self._voci():
            if v.checkState(0) == Qt.CheckState.Checked:
                n += 1
                tot += v.data(1, Qt.ItemDataRole.UserRole) or 0
        return tot, n

    def scelte(self):
        categorie, sel, escl = set(), [], []
        for v, d in self._voci():
            if v.checkState(0) == Qt.CheckState.Checked:
                categorie.add(d[1])
                sel.append((d[1], d[2]))
            else:
                escl.append((d[1], d[2]))
        return sorted(categorie), sel, escl

    def riepilogo(self):
        righe = []
        for cid, cat in self.categorie.items():
            if cat.isHidden():
                continue
            accese = [cat.child(i) for i in range(cat.childCount())
                      if cat.child(i).flags() & Qt.ItemFlag.ItemIsUserCheckable
                      and cat.child(i).checkState(0) == Qt.CheckState.Checked]
            if not accese:
                continue
            tot = sum(x.data(1, Qt.ItemDataRole.UserRole) or 0 for x in accese)
            righe.append((cat.text(0), len(accese), tot, [x.text(0) for x in accese]))
        return righe


# ------------------------------------------------------------------ pagine

class PaginaHome(Pagina):
    def __init__(self, f):
        super().__init__(f, TITOLO, "Salva app, impostazioni e dati di questo sistema e ripristinali su un'altra distribuzione o su un altro computer.")
        self.indietro.hide()
        self.sistema = Testo("Leggo le informazioni sul sistema...")
        self.corpo.addWidget(self.sistema)
        self.corpo.addSpacing(6)
        self.s_salva = Scheda("document-save", "Salva questo sistema",
                              "Crea o aggiorna la copia su un disco esterno. Le volte successive copia solo le differenze.",
                              QStyle.StandardPixmap.SP_DialogSaveButton)
        self.s_salva.clicked.connect(lambda: self.f.inizia("esporta"))
        self.corpo.addWidget(self.s_salva)
        self.s_ripristina = Scheda("document-revert", "Ripristina una copia",
                                   "Riporta su questo sistema programmi, impostazioni, browser, chiavi e file. Puoi prima vedere un'anteprima.",
                                   QStyle.StandardPixmap.SP_DialogResetButton)
        self.s_ripristina.clicked.connect(lambda: self.f.inizia("ripristina"))
        self.corpo.addWidget(self.s_ripristina)
        self.s_auto = Scheda("chronometer", "Copia automatica", "Aggiorna la copia da sola ogni settimana, se il disco è collegato.",
                             QStyle.StandardPixmap.SP_BrowserReload)
        self.s_auto.clicked.connect(lambda: self.f.vai(self.f.p_pianifica))
        self.corpo.addWidget(self.s_auto)
        self.corpo.addStretch(1)
        self.menu = QPushButton("Aggiungi al menu delle applicazioni")
        self.menu.clicked.connect(self.aggiungi_menu)
        self.barra.insertWidget(0, self.menu)
        self.registri = QPushButton("Registri")
        self.registri.setToolTip("Apre la cartella con i registri delle operazioni")
        self.registri.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(
            os.path.join(os.environ.get("XDG_STATE_HOME", os.path.expanduser("~/.local/state")), "migrazione-linux"))))
        self.barra.addWidget(self.registri)

    def entra(self):
        self.f.esegui_rapido(["_info"], self._info)

    def _info(self, rc, righe):
        info = {}
        for r in righe:
            c = campi(r)
            if len(c) >= 3 and c[0] == "I":
                info[c[1]] = c[2]
        self.f.stato.info = info
        desktop = info.get("desktop", "")
        if info.get("versione_desktop"):
            desktop += " " + info["versione_desktop"]
        self.sistema.setText(f"Questo sistema: {info.get('distro', 'Linux')} · {desktop or 'desktop sconosciuto'} · "
                             f"{info.get('utente', '')}@{info.get('host', '')}")
        if info.get("attiva") == "1":
            ultima = info.get("ultima") or "non ancora eseguita"
            self.s_auto.imposta_descrizione(f"Attiva, in {info.get('dest', '')}. Ultima copia: {ultima}.")
        else:
            self.s_auto.imposta_descrizione("Non attiva. Aggiorna la copia da sola, se il disco è collegato.")
        self.menu.setVisible(info.get("nel_menu") != "1")

    def aggiungi_menu(self):
        def fatto(rc, _r):
            if rc == 0:
                self.menu.hide()
                QMessageBox.information(self, TITOLO, "Migrazione Linux è nel menu delle applicazioni.")
        self.f.esegui_rapido(["_installa-menu"], fatto)


class PaginaDestinazione(Pagina):
    def __init__(self, f):
        super().__init__(f, "Dove salvo la copia?",
                         "Scegli un disco diverso da quello che formatterai: un disco esterno o un altro disco interno. "
                         "Se il disco non compare, aprilo una volta dal gestore file e premi Aggiorna.")
        self.lista = QListWidget()
        self.lista.setSpacing(4)
        self.lista.currentItemChanged.connect(self._scelto)
        self.corpo.addWidget(self.lista, 1)
        riga = QHBoxLayout()
        b = QPushButton("Aggiorna")
        b.clicked.connect(self.entra)
        riga.addWidget(b)
        b = QPushButton("Scegli un'altra cartella...")
        b.clicked.connect(self.scegli)
        riga.addWidget(b)
        riga.addStretch(1)
        self.corpo.addLayout(riga)
        self.dettaglio = Testo("", False)
        self.corpo.addWidget(self.dettaglio)
        self.avanti = self.pulsante("Avanti", self.prosegui, True)
        self.avanti.setEnabled(False)

    def entra(self):
        self.lista.clear()
        self.dettaglio.setText("Cerco i dischi collegati...")
        self.f.esegui_rapido(["_destinazioni"], self._dischi)

    def _dischi(self, rc, righe):
        for r in righe:
            c = campi(r)
            if len(c) < 8 or c[0] != "D":
                continue
            _, percorso, fs, libero, totale, etichetta, modo, stesso = c[:8]
            self._aggiungi(percorso, fs, int(libero or 0), int(totale or 0), etichetta, modo, stesso == "1")
        prec = self.f.stato.info.get("dest", "")
        if prec and os.path.isdir(prec) and not any(self.lista.item(i).data(Qt.ItemDataRole.UserRole)[0] == prec
                                                     for i in range(self.lista.count())):
            fs, lib, tot = info_cartella(prec)
            self._aggiungi(prec, fs, lib, tot, "Destinazione usata l'ultima volta", modo_per_fs(fs), False)
        if self.lista.count() == 0:
            self.dettaglio.setText("Nessun disco esterno trovato. Collegane uno o scegli una cartella.")
        else:
            self.dettaglio.setText("")
            for i in range(self.lista.count()):
                if self.lista.item(i).data(Qt.ItemDataRole.UserRole)[0] == prec:
                    self.lista.setCurrentRow(i)

    def _aggiungi(self, percorso, fs, libero, totale, etichetta, modo, stesso):
        modi = {"specchio": "copia a specchio, le volte successive solo le differenze",
                "archivio": "archivi tar (disco non Linux)", "fat": "FAT32: non adatto (file oltre 4 GB)"}
        testo = f"{etichetta}  ·  {percorso}\n{fs or '?'} · {umano(libero) or '0'} liberi su {umano(totale) or '?'} · {modi.get(modo, modo)}"
        if stesso:
            testo += "\nAttenzione: è sullo stesso disco della home"
        it = QListWidgetItem(QIcon.fromTheme("drive-harddisk"), testo)
        it.setData(Qt.ItemDataRole.UserRole, (percorso, fs, libero, modo, stesso))
        if modo == "fat":
            it.setFlags(Qt.ItemFlag.NoItemFlags)
        self.lista.addItem(it)

    def scegli(self):
        d = QFileDialog.getExistingDirectory(self, "Cartella in cui salvare la copia", os.path.expanduser("~"))
        if not d:
            return
        fs, libero, totale = info_cartella(d)
        self._aggiungi(d, fs, libero, totale, os.path.basename(d) or d, modo_per_fs(fs), False)
        self.lista.setCurrentRow(self.lista.count() - 1)

    def _scelto(self, it, _p=None):
        if it is None:
            self.avanti.setEnabled(False)
            return
        percorso, fs, libero, modo, stesso = it.data(Qt.ItemDataRole.UserRole)
        st = self.f.stato
        st.dest, st.dest_fs, st.dest_libero = percorso, fs, libero
        host = st.info.get("host", "host")
        msg = f"La copia andrà in {os.path.join(percorso, 'migrazione-linux-' + host)}."
        if stesso:
            msg += " Se reinstalli formattando quel disco, perdi anche la copia."
        self.dettaglio.setText(msg)
        self.avanti.setEnabled(modo != "fat")

    def prosegui(self):
        self.f.vai(self.f.p_contenuto)


class PaginaContenuto(Pagina):
    def __init__(self, f):
        super().__init__(f, "Cosa salvo?")
        self.carica = QProgressBar()
        self.carica.setRange(0, 0)
        self.carica.setTextVisible(False)
        self.carica.setMaximumHeight(6)
        self.corpo.addWidget(self.carica)
        self.albero = AlberoScelte("Spazio libero")
        self.albero.cambiato.connect(self._controlla)
        self.corpo.addWidget(self.albero, 1)
        self.avanti = self.pulsante("Avanti", self.prosegui, True)
        self.cmd = None

    def entra(self):
        st = self.f.stato
        self.albero.pulisci()
        self.avanti.setEnabled(False)
        self.carica.show()
        st.inventario = []
        if st.azione == "ripristina":
            self.titolo.setText("Cosa ripristino?")
            self.albero.testo_totale = "Spazio libero nella home"
            self.albero.limite = info_cartella(os.path.expanduser("~"))[1]
            self.sottotitolo.setText("Controllo cosa contiene la copia e cosa manca su questo sistema: "
                                     "la verifica dei programmi disponibili può richiedere un minuto.")
            args = ["_inventario-ripristino", "--da", st.copia]
        else:
            self.titolo.setText("Cosa salvo?" if st.azione == "esporta" else "Cosa includo nella copia automatica?")
            self.albero.testo_totale = "Spazio libero sulla destinazione"
            self.albero.limite = st.dest_libero
            self.sottotitolo.setText("Analizzo la home per mostrarti cosa occupa spazio: può richiedere qualche minuto. "
                                     "L'elenco di app, pacchetti, servizi e impostazioni di sistema viene salvato sempre.")
            args = ["_inventario-esporta"]
        self.sottotitolo.show()
        self.cmd = self.f.comando(args, riga=self._riga, finito=self._fine)

    def _riga(self, r):
        st = self.f.stato
        c = campi(r)
        if not c or c[0] not in ("I", "C", "V"):
            if r.startswith("@@ERRORE"):
                QMessageBox.warning(self, TITOLO, r[9:])
            return
        st.inventario.append(r)
        if c[0] == "I" and len(c) >= 3:
            st.copia_info[c[1]] = c[2]
            if c[1] == "avviso":
                self.albero.aggiungi_info(c[2])
        elif c[0] == "C" and len(c) >= 5:
            self.albero.aggiungi_categoria(c[1], c[2], c[3], c[4])
        elif c[0] == "V" and len(c) >= 7:
            self.albero.aggiungi_voce(c[1], c[2], c[3], c[4], c[5], c[6])

    def _fine(self, rc):
        st = self.f.stato
        self.carica.hide()
        self.albero.fine_caricamento()
        if st.azione == "ripristina":
            i = st.copia_info
            self.sottotitolo.setText(f"Copia di {i.get('host', '?')} ({i.get('sorgente', '?')}) del {i.get('data', '?')}, "
                                     f"su {i.get('destinazione', 'questo sistema')}. Le voci con la i sono da fare a mano.")
        else:
            self.sottotitolo.setText("Le dimensioni sono indicative. L'elenco di app, pacchetti, servizi e impostazioni "
                                     "di sistema viene salvato sempre.")
        if rc != 0 and not st.inventario:
            QMessageBox.warning(self, TITOLO, "Non sono riuscito a leggere l'inventario. Dettagli nei registri.")
        self._controlla()

    def _controlla(self):
        _c, sel, _e = self.albero.scelte()
        self.avanti.setEnabled(bool(sel) and (self.carica.isHidden()))

    def prosegui(self):
        st = self.f.stato
        st.categorie, st.voci_sel, st.voci_escl = self.albero.scelte()
        st.riepilogo = self.albero.riepilogo()
        if st.azione == "configura":
            self.f.salva_scelte_auto()
        elif st.azione == "esporta" and ({"segreti", "rete"} & set(st.categorie)):
            self.f.vai(self.f.p_protezione)
        else:
            self.f.vai(self.f.p_riepilogo)


class PaginaProtezione(Pagina):
    def __init__(self, f):
        super().__init__(f, "Proteggo chiavi e password?",
                         "Chiavi SSH e GPG, password salvate e connessioni di rete sono dati sensibili. "
                         "Cifrandoli con una password, chi trova il disco non può leggerli. La password ti servirà per il ripristino.")
        self.gruppo = QButtonGroup(self)
        self.cifra = QRadioButton("Cifra con una password (consigliato)")
        self.chiaro = QRadioButton("Salva senza cifratura")
        self.gruppo.addButton(self.cifra)
        self.gruppo.addButton(self.chiaro)
        self.cifra.setChecked(True)
        self.corpo.addWidget(self.cifra)
        self.p1 = QLineEdit()
        self.p1.setEchoMode(QLineEdit.EchoMode.Password)
        self.p1.setPlaceholderText("Password (almeno 8 caratteri)")
        self.p2 = QLineEdit()
        self.p2.setEchoMode(QLineEdit.EchoMode.Password)
        self.p2.setPlaceholderText("Ripeti la password")
        for w in (self.p1, self.p2):
            w.setMaximumWidth(420)
            w.textChanged.connect(self._controlla)
            self.corpo.addWidget(w)
        self.mostra = QPushButton("Mostra la password")
        self.mostra.setCheckable(True)
        self.mostra.toggled.connect(lambda v: [w.setEchoMode(QLineEdit.EchoMode.Normal if v else QLineEdit.EchoMode.Password)
                                               for w in (self.p1, self.p2)])
        self.mostra.setMaximumWidth(200)
        self.corpo.addWidget(self.mostra)
        self.esito = Testo("", False)
        self.corpo.addWidget(self.esito)
        self.corpo.addSpacing(8)
        self.corpo.addWidget(self.chiaro)
        self.corpo.addStretch(1)
        self.gruppo.buttonToggled.connect(self._controlla)
        self.avanti = self.pulsante("Avanti", self.prosegui, True)

    def entra(self):
        self._controlla()

    def _controlla(self, *_):
        cifra = self.cifra.isChecked()
        for w in (self.p1, self.p2, self.mostra):
            w.setEnabled(cifra)
        ok = True
        if cifra:
            if len(self.p1.text()) < 8:
                self.esito.setText("La password deve avere almeno 8 caratteri.")
                ok = False
            elif self.p1.text() != self.p2.text():
                self.esito.setText("Le due password non coincidono.")
                ok = False
            else:
                self.esito.setText("Conservala in un posto sicuro: senza password chiavi e connessioni non si possono ripristinare.")
        else:
            self.esito.setText("")
        self.avanti.setEnabled(ok)

    def prosegui(self):
        st = self.f.stato
        if self.cifra.isChecked():
            st.segreti, st.password = "cifrati", self.p1.text()
        else:
            st.segreti, st.password = "in_chiaro", ""
        self.f.vai(self.f.p_riepilogo)


class PaginaRiepilogo(Pagina):
    def __init__(self, f):
        super().__init__(f, "Riepilogo")
        self.testo = QTextBrowser()
        self.corpo.addWidget(self.testo, 1)
        self.b_anteprima = self.pulsante("Anteprima", lambda: self.avvia(True))
        self.b_anteprima.setToolTip("Mostra cosa farei, senza modificare nulla")
        self.b_avvia = self.pulsante("Avvia", lambda: self.avvia(False), True)

    def entra(self):
        st = self.f.stato
        righe = getattr(st, "riepilogo", [])
        h = []
        if st.azione == "esporta":
            self.titolo.setText("Pronto per la copia")
            self.b_anteprima.hide()
            self.b_avvia.setText("Avvia la copia")
            modo = modo_per_fs(st.dest_fs)
            h.append(f"<p><b>Destinazione:</b> {esc(st.dest)} ({esc(st.dest_fs)}, "
                     f"{'copia a specchio' if modo == 'specchio' else 'archivi tar'}).</p>")
            if st.segreti:
                h.append("<p><b>Chiavi e password:</b> " + ("cifrate con la tua password" if st.segreti == "cifrati" else "senza cifratura") + ".</p>")
            h.append("<p>Sempre incluso: elenco di app, pacchetti, Homebrew, container, servizi, file personalizzati in /etc, "
                     "impostazioni di sistema, sfondi.</p>")
        else:
            self.titolo.setText("Pronto per il ripristino")
            self.b_anteprima.show()
            self.b_avvia.setText("Ripristina")
            i = st.copia_info
            h.append(f"<p><b>Copia:</b> {esc(i.get('host', ''))} ({esc(i.get('sorgente', ''))}), del {esc(i.get('data', ''))}.<br>"
                     f"<b>Su:</b> {esc(i.get('destinazione', ''))}.</p>")
            h.append("<p>I file che verranno sostituiti finiscono in <i>~/.migrazione-precedenti</i>. "
                     "Ti verrà chiesta la password di amministratore al massimo due volte: per installare i programmi e per le impostazioni di sistema. "
                     "Se ripristini le impostazioni del desktop, il pannello viene chiuso durante la copia e alla fine conviene riavviare.</p>")
            if st.password:
                h.append("<p>Chiavi e dati di rete: la password della copia è corretta.</p>")
            elif i.get("cifrata") == "1":
                h.append("<p>Chiavi e dati di rete cifrati: senza password verranno saltati.</p>")
        h.append("<ul>")
        for nome, n, tot, voci in righe:
            dett = ", ".join(voci[:6]) + (f" e altre {len(voci) - 6}" if len(voci) > 6 else "")
            h.append(f"<li><b>{esc(nome)}</b>: {n} {'voce' if n == 1 else 'voci'}"
                     f"{', circa ' + umano(tot) if tot else ''}<br><small>{esc(dett)}</small></li>")
        h.append("</ul>")
        self.testo.setHtml("".join(h))

    def avvia(self, anteprima):
        self.f.stato.anteprima = anteprima
        self.f.vai(self.f.p_esecuzione)


def esc(t):
    return (t or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


class PaginaEsecuzione(Pagina):
    def __init__(self, f):
        super().__init__(f, "Copia in corso")
        self.indietro.hide()
        self.passo = Titolo("", 2)
        self.corpo.addWidget(self.passo)
        self.barra_av = QProgressBar()
        self.barra_av.setRange(0, 0)
        self.corpo.addWidget(self.barra_av)
        self.banner = QLabel()
        self.banner.setWordWrap(True)
        self.banner.setProperty("ruolo", "banner")
        self.banner.hide()
        self.corpo.addWidget(self.banner)
        div = QSplitter(Qt.Orientation.Vertical)
        self.messaggi = QListWidget()
        self.messaggi.setWordWrap(True)
        div.addWidget(self.messaggi)
        self.registro = QPlainTextEdit()
        self.registro.setReadOnly(True)
        self.registro.setMaximumBlockCount(5000)
        f2 = QFont("monospace")
        f2.setStyleHint(QFont.StyleHint.Monospace)
        self.registro.setFont(f2)
        self.registro.hide()
        div.addWidget(self.registro)
        self.corpo.addWidget(div, 1)
        self.dettagli = QPushButton("Mostra i dettagli")
        self.dettagli.setCheckable(True)
        self.dettagli.toggled.connect(lambda v: (self.registro.setVisible(v),
                                                 self.dettagli.setText("Nascondi i dettagli" if v else "Mostra i dettagli")))
        self.barra.insertWidget(0, self.dettagli)
        self.ferma = self.pulsante("Interrompi", self.interrompi)
        self.cmd = None
        self.resoconto = ""
        self.riavvio = False
        self.errore = ""
        self.piano = ""
        self.inventario = ""

    def entra(self):
        st = self.f.stato
        self.messaggi.clear()
        self.registro.clear()
        self.banner.hide()
        self.resoconto, self.riavvio, self.errore = "", False, ""
        self.ferma.setEnabled(True)
        if st.azione == "esporta":
            self.titolo.setText("Copia in corso")
        else:
            self.titolo.setText("Anteprima del ripristino" if st.anteprima else "Ripristino in corso")
        self.passo.setText("Preparo...")
        self.barra_av.setRange(0, 0)
        cartella = cartella_temporanea()
        self.piano = os.path.join(cartella, "piano.tsv")
        self.inventario = os.path.join(cartella, "inventario.tsv")
        with open(self.inventario, "w", encoding="utf-8") as fh:
            fh.write("\n".join(st.inventario) + "\n")
        with open(self.piano, "w", encoding="utf-8") as fh:
            fh.write(self.f.testo_piano())
        ambiente = {"MIGR_INVENTARIO": self.inventario}
        ingresso = None
        if st.password:
            ambiente["MIGR_PASSWORD_STDIN"] = "1"
            ingresso = st.password + "\n"
        if self.f.askpass:
            ambiente["MIGR_ASKPASS"] = self.f.askpass
        self.cmd = self.f.comando(["_esegui", "--piano", self.piano], riga=self._riga, finito=self._fine,
                                  ingresso=ingresso, ambiente=ambiente)

    def _messaggio(self, icona, testo, ruolo):
        it = QListWidgetItem(self.style().standardIcon(icona), testo.replace("\\n", "\n"))
        it.setData(Qt.ItemDataRole.UserRole, ruolo)
        self.messaggi.addItem(it)
        self.messaggi.scrollToBottom()

    def _riga(self, r):
        if not r.startswith("@@"):
            self.registro.appendPlainText(r)
            return
        tipo, _, resto = r[2:].partition(" ")
        if tipo == "PASSO":
            _n, _, titolo = resto.partition(" ")
            self.passo.setText(titolo)
            self.barra_av.setRange(0, 0)
            self.banner.hide()
            self.registro.appendPlainText(f"==> {titolo}")
        elif tipo == "PERC":
            try:
                self.barra_av.setRange(0, 100)
                self.barra_av.setValue(int(resto))
            except ValueError:
                pass
        elif tipo == "OK":
            self.banner.hide()
            self._messaggio(QStyle.StandardPixmap.SP_DialogApplyButton, resto, "ok")
        elif tipo == "AVVISO":
            self.banner.hide()
            self._messaggio(QStyle.StandardPixmap.SP_MessageBoxWarning, resto, "avviso")
        elif tipo == "MANUALE":
            self._messaggio(QStyle.StandardPixmap.SP_MessageBoxInformation, resto, "manuale")
        elif tipo == "ERRORE":
            self.errore = resto
            self._messaggio(QStyle.StandardPixmap.SP_MessageBoxCritical, resto, "errore")
        elif tipo == "ROOT":
            self.banner.setText(f"Serve la password di amministratore ({resto}): inseriscila nella finestra che si è aperta.")
            self.banner.show()
        elif tipo == "RESOCONTO":
            self.resoconto = resto
        elif tipo == "RIAVVIO":
            self.riavvio = True
        elif tipo == "SPAZIO":
            try:
                tot, lib = (int(x) for x in resto.split())
                self.registro.appendPlainText(f"Da scrivere: {umano(tot)}, spazio libero: {umano(lib)}")
            except ValueError:
                pass

    def _fine(self, rc):
        self.ferma.setEnabled(False)
        self.barra_av.setRange(0, 100)
        self.barra_av.setValue(100)
        self.banner.hide()
        self.f.p_fine.imposta(rc, self.resoconto, self.riavvio, self.errore,
                              "\n".join(self.cmd.righe[-60:]) if self.cmd else "")
        self.f.vai(self.f.p_fine, storia=False)

    def interrompi(self):
        if QMessageBox.question(self, TITOLO, "Interrompo l'operazione? Quello già fatto resta, il resto no.") == QMessageBox.StandardButton.Yes:
            if self.cmd:
                self.cmd.interrompi()


class PaginaFine(Pagina):
    def __init__(self, f):
        super().__init__(f, "Fatto")
        self.indietro.hide()
        self.esito = Testo("", False)
        self.corpo.addWidget(self.esito)
        self.testo = QTextBrowser()
        self.corpo.addWidget(self.testo, 1)
        self.apri = self.pulsante("Apri la cartella della copia", self.apri_copia)
        self.riavvia = self.pulsante("Riavvia ora", self.riavvia_ora)
        self.pulsante("Torna all'inizio", lambda: self.f.vai(self.f.p_home, azzera=True), True)
        self.percorso_copia = ""

    def imposta(self, rc, resoconto, riavvio, errore, coda):
        st = self.f.stato
        testo = ""
        if resoconto and os.path.isfile(resoconto):
            with open(resoconto, encoding="utf-8", errors="replace") as fh:
                testo = fh.read()
        if rc == 0:
            if st.azione == "esporta":
                self.titolo.setText("Copia completata")
            elif st.anteprima:
                self.titolo.setText("Anteprima completata")
            else:
                self.titolo.setText("Ripristino completato")
            avvisi = testo.count("\n  • ") and ("Da controllare:" in testo)
            self.esito.setText("Controlla le voci in Da controllare e Da fare a mano." if avvisi else "Tutto è andato a buon fine.")
        else:
            self.titolo.setText("Operazione non completata")
            self.esito.setText(errore or "Qualcosa non ha funzionato: guarda i dettagli qui sotto e il registro.")
            if not testo:
                testo = coda
        self.testo.setPlainText(testo)
        self.percorso_copia = ""
        for riga in testo.splitlines():
            if riga.startswith("Copia in: "):
                self.percorso_copia = riga[10:].strip()
        self.apri.setVisible(bool(self.percorso_copia))
        self.riavvia.setVisible(riavvio and st.azione == "ripristina" and not st.anteprima)
        if st.azione == "ripristina" and st.anteprima and rc == 0:
            self.riavvia.setVisible(False)

    def apri_copia(self):
        QDesktopServices.openUrl(QUrl.fromLocalFile(self.percorso_copia))

    def riavvia_ora(self):
        if QMessageBox.question(self, TITOLO, "Riavvio il computer adesso? Salva il lavoro aperto negli altri programmi.") == QMessageBox.StandardButton.Yes:
            subprocess.Popen(["systemctl", "reboot"])


class PaginaCopie(Pagina):
    def __init__(self, f):
        super().__init__(f, "Quale copia ripristino?",
                         "Collega il disco con la copia. Se non compare, aprilo una volta dal gestore file e premi Aggiorna.")
        self.lista = QListWidget()
        self.lista.setSpacing(4)
        self.lista.currentItemChanged.connect(lambda it, _p=None: self.avanti.setEnabled(it is not None))
        self.lista.itemDoubleClicked.connect(lambda _it: self.prosegui())
        self.corpo.addWidget(self.lista, 1)
        riga = QHBoxLayout()
        b = QPushButton("Aggiorna")
        b.clicked.connect(self.entra)
        riga.addWidget(b)
        b = QPushButton("Cerca in un'altra cartella...")
        b.clicked.connect(self.scegli)
        riga.addWidget(b)
        riga.addStretch(1)
        self.corpo.addLayout(riga)
        self.nota = Testo("")
        self.corpo.addWidget(self.nota)
        self.avanti = self.pulsante("Avanti", self.prosegui, True)
        self.avanti.setEnabled(False)

    def entra(self):
        self.lista.clear()
        self.nota.setText("Cerco le copie nei dischi collegati...")
        qui = os.path.dirname(os.path.abspath(MOTORE))
        if os.path.isfile(os.path.join(qui, "manifest.env")):
            self._aggiungi_cartella(qui)
        self.f.esegui_rapido(["_copie"], self._copie)

    def _copie(self, rc, righe):
        for r in righe:
            c = campi(r)
            if len(c) >= 6 and c[0] == "K":
                self._aggiungi(c[1], c[2], c[3], c[4], c[5] == "1")
        self.nota.setText("" if self.lista.count() else "Nessuna copia trovata. Collega il disco o cerca in un'altra cartella.")
        if self.lista.count() and self.lista.currentRow() < 0:
            self.lista.setCurrentRow(0)

    def _aggiungi(self, percorso, host, distro, data, cifrata):
        for i in range(self.lista.count()):
            if os.path.realpath(self.lista.item(i).data(Qt.ItemDataRole.UserRole)[0]) == os.path.realpath(percorso):
                return
        testo = f"{host} · {distro}\nAggiornata il {data} · {percorso}"
        if cifrata:
            testo += "\nChiavi e dati di rete cifrati con password"
        it = QListWidgetItem(QIcon.fromTheme("folder-backup", QIcon.fromTheme("folder")), testo)
        it.setData(Qt.ItemDataRole.UserRole, (percorso, cifrata))
        self.lista.addItem(it)

    def _aggiungi_cartella(self, d):
        man = os.path.join(d, "manifest.env")
        valori = {}
        try:
            with open(man, encoding="utf-8", errors="replace") as fh:
                for riga in fh:
                    k, _, v = riga.strip().partition("=")
                    valori[k] = v.replace("\\ ", " ").strip("'\"")
        except OSError:
            return False
        cifrata = any(os.path.isfile(os.path.join(d, x)) for x in ("segreti.tar.gpg", "rete.tar.gpg"))
        self._aggiungi(d, valori.get("SRC_HOST", "?"), valori.get("SRC_NOME", "?"), valori.get("DATA", "?"), cifrata)
        return True

    def scegli(self):
        d = QFileDialog.getExistingDirectory(self, "Cartella della copia", os.path.expanduser("~"))
        if not d:
            return
        trovate = [d] if os.path.isfile(os.path.join(d, "manifest.env")) else [
            os.path.join(d, x) for x in sorted(os.listdir(d)) if x.startswith("migrazione-linux-")
            and os.path.isfile(os.path.join(d, x, "manifest.env"))]
        if not trovate:
            QMessageBox.information(self, TITOLO, "In questa cartella non c'è una copia di Migrazione Linux.")
            return
        for t in trovate:
            self._aggiungi_cartella(t)
        self.lista.setCurrentRow(self.lista.count() - 1)

    def prosegui(self):
        it = self.lista.currentItem()
        if it is None:
            return
        st = self.f.stato
        st.copia, cifrata = it.data(Qt.ItemDataRole.UserRole)
        st.copia_info = {}
        st.password = ""
        self.f.vai(self.f.p_password if cifrata else self.f.p_contenuto)


class PaginaPassword(Pagina):
    def __init__(self, f):
        super().__init__(f, "Password della copia",
                         "Chiavi, password salvate e dati di rete della copia sono cifrati. "
                         "Inserisci la password che hai scelto quando hai fatto la copia.")
        self.p = QLineEdit()
        self.p.setEchoMode(QLineEdit.EchoMode.Password)
        self.p.setMaximumWidth(420)
        self.p.returnPressed.connect(self.verifica)
        self.corpo.addWidget(self.p)
        self.esito = Testo("", False)
        self.corpo.addWidget(self.esito)
        self.corpo.addStretch(1)
        self.pulsante("Continua senza", self.salta).setToolTip("Chiavi e dati di rete non verranno ripristinati")
        self.avanti = self.pulsante("Verifica e continua", self.verifica, True)

    def entra(self):
        self.p.clear()
        self.esito.setText("")
        self.esito.setProperty("ruolo", "")
        self.p.setFocus()

    def verifica(self):
        if not self.p.text():
            return
        self.avanti.setEnabled(False)
        self.esito.setText("Verifico...")
        pw = self.p.text()

        def fatto(rc, _r):
            self.avanti.setEnabled(True)
            if rc == 0:
                self.f.stato.password = pw
                self.f.vai(self.f.p_contenuto)
            else:
                self.esito.setText("Password errata: riprova.")
                self.esito.setProperty("ruolo", "errore")
                self.esito.style().unpolish(self.esito)
                self.esito.style().polish(self.esito)
                self.p.selectAll()
        self.f.esegui_rapido(["_verifica-password", "--da", self.f.stato.copia], fatto, ingresso=pw + "\n")

    def salta(self):
        self.f.stato.password = ""
        self.f.vai(self.f.p_contenuto)


class PaginaPianifica(Pagina):
    def __init__(self, f):
        super().__init__(f, "Copia automatica",
                         "Il programma aggiorna la copia da solo, copiando solo le differenze, quando il disco di destinazione è collegato. "
                         "Usa le stesse scelte dell'ultima copia fatta a mano.")
        self.stato_testo = Testo("", False)
        self.corpo.addWidget(self.stato_testo)
        riga = QHBoxLayout()
        riga.addWidget(QLabel("Frequenza:"))
        self.freq = QComboBox()
        for v, t in FREQUENZE:
            self.freq.addItem(t, v)
        riga.addWidget(self.freq)
        riga.addStretch(1)
        self.corpo.addLayout(riga)
        self.corpo.addWidget(Testo("Chiavi, password e dati di rete nelle copie automatiche:", False))
        self.g = QButtonGroup(self)
        self.salta = QRadioButton("Escludili: resta valida l'ultima copia fatta a mano, cifrata")
        self.chiaro = QRadioButton("Includili senza cifratura (nessuno può digitare la password)")
        for b in (self.salta, self.chiaro):
            self.g.addButton(b)
            self.corpo.addWidget(b)
        self.salta.setChecked(True)
        self.corpo.addSpacing(8)
        riga = QHBoxLayout()
        self.configura = QPushButton("Scegli destinazione e contenuto...")
        self.configura.clicked.connect(lambda: self.f.inizia("configura"))
        riga.addWidget(self.configura)
        self.ora = QPushButton("Aggiorna la copia adesso")
        self.ora.clicked.connect(self.aggiorna_ora)
        riga.addWidget(self.ora)
        riga.addStretch(1)
        self.corpo.addLayout(riga)
        self.corpo.addStretch(1)
        self.disattiva = self.pulsante("Disattiva", self.disattiva_ora)
        self.attiva = self.pulsante("Attiva", self.attiva_ora, True)
        self.info = {}

    def entra(self):
        self.f.esegui_rapido(["_pianifica-stato"], self._stato)

    def _stato(self, rc, righe):
        info = {}
        for r in righe:
            c = campi(r)
            if len(c) >= 3 and c[0] == "I":
                info[c[1]] = c[2]
        self.info = info
        configurata = info.get("configurata") == "1"
        attiva = info.get("attiva") == "1"
        if attiva:
            t = f"Attiva. Destinazione: {info.get('dest', '')}. Ultima copia: {info.get('ultima') or 'non ancora eseguita'}."
        elif configurata:
            t = f"Non attiva. Destinazione scelta: {info.get('dest', '')}."
        else:
            t = "Non attiva. Prima scegli destinazione e contenuto, oppure fai una copia a mano."
        self.stato_testo.setText(t)
        i = self.freq.findData(info.get("frequenza", "weekly"))
        self.freq.setCurrentIndex(max(i, 0))
        (self.chiaro if info.get("segreti") == "in_chiaro" else self.salta).setChecked(True)
        self.attiva.setText("Salva" if attiva else "Attiva")
        self.attiva.setEnabled(configurata)
        self.disattiva.setVisible(attiva)
        self.ora.setEnabled(configurata)

    def attiva_ora(self):
        segreti = "in_chiaro" if self.chiaro.isChecked() else "salta"
        self.f.esegui_rapido(["_pianifica-attiva", self.freq.currentData(), segreti],
                             lambda rc, r: (self._esito(rc, r, "Copia automatica attiva."), self.entra()))

    def disattiva_ora(self):
        self.f.esegui_rapido(["_pianifica-disattiva"], lambda rc, r: (self._esito(rc, r, "Copia automatica disattivata."), self.entra()))

    def aggiorna_ora(self):
        self.f.esegui_rapido(["_pianifica-ora"], lambda rc, r: self._esito(
            rc, r, "Copia avviata in background: riceverai una notifica alla fine."))

    def _esito(self, rc, righe, ok):
        if rc == 0:
            QMessageBox.information(self, TITOLO, ok)
        else:
            err = [r[9:] for r in righe if r.startswith("@@ERRORE")]
            QMessageBox.warning(self, TITOLO, err[-1] if err else "Operazione non riuscita: guarda i registri.")


# ------------------------------------------------------------------ finestra

class Finestra(QMainWindow):
    def __init__(self, askpass):
        super().__init__()
        self.setWindowTitle(TITOLO)
        self.setWindowIcon(QIcon.fromTheme("drive-harddisk"))
        self.resize(1000, 720)
        self.setMinimumSize(760, 540)
        self.askpass = askpass
        self.stato = Stato()
        self.comandi = []
        self.storia = []
        self.pila = QStackedWidget()
        self.setCentralWidget(self.pila)
        self.p_home = PaginaHome(self)
        self.p_destinazione = PaginaDestinazione(self)
        self.p_contenuto = PaginaContenuto(self)
        self.p_protezione = PaginaProtezione(self)
        self.p_riepilogo = PaginaRiepilogo(self)
        self.p_esecuzione = PaginaEsecuzione(self)
        self.p_fine = PaginaFine(self)
        self.p_copie = PaginaCopie(self)
        self.p_password = PaginaPassword(self)
        self.p_pianifica = PaginaPianifica(self)
        for p in (self.p_home, self.p_destinazione, self.p_contenuto, self.p_protezione, self.p_riepilogo,
                  self.p_esecuzione, self.p_fine, self.p_copie, self.p_password, self.p_pianifica):
            self.pila.addWidget(p)
        self.vai(self.p_home, azzera=True)

    def vai(self, pagina, storia=True, azzera=False):
        attuale = self.pila.currentWidget()
        if azzera:
            self.storia = []
        elif storia and attuale is not None and attuale is not pagina and attuale not in (self.p_esecuzione, self.p_fine):
            self.storia.append(attuale)
        self.pila.setCurrentWidget(pagina)
        pagina.entra()

    def indietro(self):
        if self.storia:
            p = self.storia.pop()
            self.pila.setCurrentWidget(p)
            if p in (self.p_home, self.p_pianifica, self.p_destinazione, self.p_copie):
                p.entra()

    def inizia(self, azione):
        st = self.stato
        info = st.info
        self.stato = Stato()
        self.stato.info = info
        self.stato.azione = azione
        self.vai(self.p_copie if azione == "ripristina" else self.p_destinazione)

    def comando(self, args, riga=None, finito=None, ingresso=None, ambiente=None):
        c = Comando(args, ingresso=ingresso, ambiente=ambiente, parent=self)
        if riga:
            c.riga.connect(riga)
        if finito:
            c.finito.connect(finito)
        c.finito.connect(lambda _rc, c=c: self.comandi.remove(c) if c in self.comandi else None)
        self.comandi.append(c)
        c.avvia()
        return c

    def esegui_rapido(self, args, callback, ingresso=None):
        cmd = []

        def fine(rc):
            callback(rc, cmd[0].righe)
        cmd.append(self.comando(args, finito=fine, ingresso=ingresso))

    def testo_piano(self):
        st = self.stato
        righe = []
        if st.azione == "ripristina":
            righe += ["azione\tripristina", f"da\t{st.copia}", f"anteprima\t{1 if st.anteprima else 0}"]
        else:
            righe += ["azione\tesporta", f"dest\t{st.dest}"]
            if st.segreti:
                righe.append(f"segreti\t{st.segreti}")
        righe += [f"categoria\t{c}" for c in st.categorie]
        righe += [f"voce\t{c}\t{v}" for c, v in st.voci_sel]
        righe += [f"escluso\t{c}\t{v}" for c, v in st.voci_escl]
        return "\n".join(righe) + "\n"

    def salva_scelte_auto(self):
        cartella = cartella_temporanea()
        piano = os.path.join(cartella, "piano.tsv")
        with open(piano, "w", encoding="utf-8") as fh:
            fh.write(self.testo_piano())

        def fatto(rc, righe):
            if rc == 0:
                QMessageBox.information(self, TITOLO, "Scelte salvate. Ora puoi attivare la copia automatica.")
                self.storia = [self.p_home]
                self.pila.setCurrentWidget(self.p_pianifica)
                self.p_pianifica.entra()
            else:
                QMessageBox.warning(self, TITOLO, "Non sono riuscito a salvare le scelte.")
        self.esegui_rapido(["_salva-scelte", "--piano", piano], fatto)

    def closeEvent(self, evento):
        if self.pila.currentWidget() is self.p_esecuzione and self.p_esecuzione.ferma.isEnabled():
            if QMessageBox.question(self, TITOLO, "Un'operazione è in corso. Chiudendo la interrompi: continuo?") != QMessageBox.StandardButton.Yes:
                evento.ignore()
                return
        for c in list(self.comandi):
            c.interrompi()
        evento.accept()


# ------------------------------------------------------------------ aspetto

def tema_scuro(app):
    try:
        schema = app.styleHints().colorScheme()
        if schema == Qt.ColorScheme.Dark:
            return True
        if schema == Qt.ColorScheme.Light:
            return False
    except AttributeError:
        pass
    kde = os.path.expanduser("~/.config/kdeglobals")
    try:
        sezione = ""
        with open(kde, encoding="utf-8", errors="replace") as fh:
            for riga in fh:
                riga = riga.strip()
                if riga.startswith("["):
                    sezione = riga
                elif sezione == "[Colors:Window]" and riga.startswith("BackgroundNormal="):
                    r, g, b = (int(x) for x in riga.split("=", 1)[1].split(",")[:3])
                    return (0.299 * r + 0.587 * g + 0.114 * b) < 128
    except (OSError, ValueError):
        pass
    try:
        out = subprocess.run(["gsettings", "get", "org.gnome.desktop.interface", "color-scheme"],
                             capture_output=True, text=True, timeout=3).stdout
        return "dark" in out
    except (OSError, subprocess.TimeoutExpired):
        return False


def immagini_caselle(colore):
    """Segno di spunta e trattino per le caselle, disegnati al volo."""
    cartella = cartella_temporanea()
    percorsi = {}
    for nome in ("spunta", "parziale"):
        pm = QPixmap(32, 32)
        pm.fill(Qt.GlobalColor.transparent)
        pittore = QPainter(pm)
        pittore.setRenderHint(QPainter.RenderHint.Antialiasing)
        penna = QPen(QColor(colore), 4.5)
        penna.setCapStyle(Qt.PenCapStyle.RoundCap)
        penna.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        pittore.setPen(penna)
        if nome == "spunta":
            pittore.drawPolyline([QPointF(8, 17), QPointF(14, 23), QPointF(25, 10)])
        else:
            pittore.drawLine(QPointF(9, 16), QPointF(23, 16))
        pittore.end()
        percorsi[nome] = os.path.join(cartella, nome + ".png")
        pm.save(percorsi[nome])
    return percorsi


def applica_aspetto(app):
    app.setStyle("Fusion")
    scuro = tema_scuro(app)
    if scuro:
        c = dict(sfondo="#1d2026", superficie="#262a31", alternata="#2b3038", testo="#e8eaed", secondario="#a7adb7",
                 bordo="#3a404a", casella="#8b93a1", accento="#4c8dff", accento_testo="#ffffff", errore="#ff8a80", banner="#3a3220")
    else:
        c = dict(sfondo="#f4f5f7", superficie="#ffffff", alternata="#f7f8fa", testo="#1d2026", secondario="#59606b",
                 bordo="#d5d9e0", casella="#6b7280", accento="#2563eb", accento_testo="#ffffff", errore="#c62828", banner="#fff4d6")
    p = QPalette()
    p.setColor(QPalette.ColorRole.Window, QColor(c["sfondo"]))
    p.setColor(QPalette.ColorRole.WindowText, QColor(c["testo"]))
    p.setColor(QPalette.ColorRole.Base, QColor(c["superficie"]))
    p.setColor(QPalette.ColorRole.AlternateBase, QColor(c["alternata"]))
    p.setColor(QPalette.ColorRole.Text, QColor(c["testo"]))
    p.setColor(QPalette.ColorRole.Button, QColor(c["superficie"]))
    p.setColor(QPalette.ColorRole.ButtonText, QColor(c["testo"]))
    p.setColor(QPalette.ColorRole.Highlight, QColor(c["accento"]))
    p.setColor(QPalette.ColorRole.HighlightedText, QColor(c["accento_testo"]))
    p.setColor(QPalette.ColorRole.ToolTipBase, QColor(c["superficie"]))
    p.setColor(QPalette.ColorRole.ToolTipText, QColor(c["testo"]))
    p.setColor(QPalette.ColorRole.PlaceholderText, QColor(c["secondario"]))
    p.setColor(QPalette.ColorRole.Link, QColor(c["accento"]))
    p.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText, QColor(c["secondario"]))
    p.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text, QColor(c["secondario"]))
    p.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.WindowText, QColor(c["secondario"]))
    app.setPalette(p)
    img = immagini_caselle(c["accento_testo"])
    app.setStyleSheet(f"""
        QTreeView::indicator {{ width: 16px; height: 16px; border: 1px solid {c['casella']}; border-radius: 4px; background: {c['superficie']}; }}
        QTreeView::indicator:hover {{ border-color: {c['accento']}; }}
        QTreeView::indicator:checked {{ background: {c['accento']}; border-color: {c['accento']}; image: url({img['spunta']}); }}
        QTreeView::indicator:indeterminate {{ background: {c['accento']}; border-color: {c['accento']}; image: url({img['parziale']}); }}
        QTreeView::item {{ padding: 3px 0px; }}
        QTreeView::item:selected {{ background: {c['accento']}; color: {c['accento_testo']}; }}
        QLabel[ruolo="secondario"] {{ color: {c['secondario']}; }}
        QLabel[ruolo="errore"] {{ color: {c['errore']}; font-weight: 600; }}
        QLabel[ruolo="banner"] {{ background: {c['banner']}; border: 1px solid {c['bordo']}; border-radius: 6px; padding: 8px 10px; }}
        QPushButton {{ padding: 7px 14px; border: 1px solid {c['bordo']}; border-radius: 6px; background: {c['superficie']}; }}
        QPushButton:hover {{ border-color: {c['accento']}; }}
        QPushButton:focus {{ border: 2px solid {c['accento']}; }}
        QPushButton:disabled {{ color: {c['secondario']}; }}
        QPushButton[ruolo="primario"] {{ background: {c['accento']}; color: {c['accento_testo']}; border-color: {c['accento']}; font-weight: 600; }}
        QPushButton[ruolo="primario"]:disabled {{ background: {c['bordo']}; border-color: {c['bordo']}; color: {c['secondario']}; }}
        QPushButton[ruolo="scheda"] {{ text-align: left; padding: 0; border-radius: 10px; }}
        QPushButton[ruolo="scheda"]:hover {{ border: 2px solid {c['accento']}; }}
        QTreeWidget, QListWidget, QTextBrowser, QPlainTextEdit, QLineEdit, QComboBox {{ border: 1px solid {c['bordo']}; border-radius: 6px; }}
        QLineEdit {{ padding: 6px 8px; background: {c['superficie']}; }}
        QComboBox {{ padding: 5px 10px; background: {c['superficie']}; min-width: 160px; }}
        QLineEdit:focus, QTreeWidget:focus, QListWidget:focus {{ border: 2px solid {c['accento']}; }}
        QListWidget::item {{ padding: 8px; border-radius: 6px; }}
        QProgressBar {{ border: 1px solid {c['bordo']}; border-radius: 4px; text-align: center; min-height: 10px; }}
        QProgressBar::chunk {{ background: {c['accento']}; border-radius: 3px; }}
    """)
    if not QIcon.themeName():
        for nome in ("breeze-dark" if scuro else "breeze", "breeze", "Adwaita", "hicolor"):
            if os.path.isdir(f"/usr/share/icons/{nome}"):
                QIcon.setThemeName(nome)
                break


def chiedi_password(app, messaggio):
    applica_aspetto(app)
    from PySide6.QtWidgets import QInputDialog
    testo, ok = QInputDialog.getText(None, TITOLO, messaggio or "Password di amministratore", QLineEdit.EchoMode.Password)
    if ok:
        print(testo)
        return 0
    return 1


def main():
    global MOTORE
    argomenti = sys.argv[1:]
    if argomenti and argomenti[0] == "--askpass":
        app = QApplication(sys.argv[:1])
        return chiedi_password(app, " ".join(argomenti[1:]))
    if "--motore" in argomenti:
        MOTORE = argomenti[argomenti.index("--motore") + 1]
    if not MOTORE or not os.path.isfile(MOTORE):
        print("Uso: gui.py --motore /percorso/migrazione-linux.sh", file=sys.stderr)
        return 2
    QGuiApplication.setDesktopFileName("migrazione-linux")
    app = QApplication(sys.argv[:1])
    app.setApplicationName(TITOLO)
    applica_aspetto(app)
    askpass = ""
    try:
        cartella = cartella_temporanea()
        askpass = os.path.join(cartella, "askpass")
        with open(askpass, "w", encoding="utf-8") as fh:
            fh.write(f'#!/bin/sh\nexec "{sys.executable}" "{os.path.abspath(__file__)}" --askpass "$@"\n')
        os.chmod(askpass, 0o700)
    except OSError:
        askpass = ""
    finestra = Finestra(askpass)
    finestra.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
MIGRAZIONE_GUI_FINE
}

main "$@"
