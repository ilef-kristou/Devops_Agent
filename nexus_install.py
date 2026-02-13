from datetime import datetime
import os
from urllib.parse import urlparse

from ssh_module import run_ssh_command


LOG_FILE_PATH = "nexus_install.log"


# --- Déclaration des types d'OS / gestionnaires ---

# Types supportés par le bot pour le moment.
# - "linux_apt"      : Ubuntu / Debian utilisant apt-get (repos pointant vers Nexus)
# - "windows_choco"  : Windows utilisant Chocolatey (source Nexus configurée)
LINUX_APT = "linux_apt"
WINDOWS_CHOCO = "windows_choco"
UNKNOWN_OS = "unknown"

DEFAULT_OS_TYPE = LINUX_APT


# Alias “humains” vers de vrais paquets apt connus.
# Pour l’instant on se concentre sur quelques cas fréquents
# et on peut enrichir ce mapping au fil des besoins.
ALIAS_PACKAGES: dict[str, list[str]] = {
    "java": ["openjdk-11-jdk", "default-jre", "default-jdk"],
    "jdk": ["openjdk-11-jdk", "default-jdk"],
    "jre": ["default-jre"],
    "python": ["python3"],
    "python3": ["python3"],
    "node": ["nodejs", "npm"],
    "nodejs": ["nodejs"],
}


def _get_env(name: str, default: str | None = None) -> str | None:
    """Raccourci pour lire les variables d'env NEXUS_*."""
    return os.getenv(name, default)


def detect_os_type_remote(vm_ip: str, username: str, password: str) -> str:
    """
    Détecte dynamiquement l'OS de la VM via SSH.
    - Essaie d'abord 'uname -s' (Linux)
    - Puis 'cmd /c ver' (Windows avec OpenSSH)
    """
    # Tentative Linux
    out = run_ssh_command(vm_ip, 22, username, password, "uname -s || echo ''")
    if isinstance(out, str) and "Linux" in out:
        return LINUX_APT

    # Tentative Windows (via cmd)
    out = run_ssh_command(vm_ip, 22, username, password, "cmd /c ver")
    if isinstance(out, str) and ("Windows" in out or "Microsoft" in out):
        return WINDOWS_CHOCO

    return UNKNOWN_OS


def _linux_marker_exists(vm_ip: str, username: str, password: str) -> bool:
    """Vérifie si la VM Linux a déjà été configurée pour Nexus."""
    cmd = "[ -f /etc/nexus_configured_by_bot ] && echo OK || echo MISSING"
    out = run_ssh_command(vm_ip, 22, username, password, cmd)
    return isinstance(out, str) and "OK" in out


def _configure_linux_apt_for_nexus(vm_ip: str, username: str, password: str) -> bool:
    """
    Configure APT sur la VM Linux pour utiliser Nexus comme référentiel principal.
    - Réécrit /etc/apt/sources.list avec les infos provenant de NEXUS_*
    - Crée /etc/apt/auth.conf si NEXUS_USERNAME/PASSWORD sont définis
    - Fait un apt-get update
    - Pose un marqueur /etc/nexus_configured_by_bot
    """
    base_url = _get_env("NEXUS_BASE_URL")
    apt_repo_path = _get_env("NEXUS_APT_REPO_PATH")
    dist = _get_env("NEXUS_APT_DIST", "focal")
    components = _get_env(
        "NEXUS_APT_COMPONENTS", "main restricted universe multiverse"
    )
    nexus_user = _get_env("NEXUS_USERNAME")
    nexus_pass = _get_env("NEXUS_PASSWORD")

    if not base_url or not apt_repo_path:
        print("❌ NEXUS_BASE_URL ou NEXUS_APT_REPO_PATH non défini dans .env")
        return False

    # Construire les lignes de sources APT
    repo_url = f"{base_url.rstrip('/')}/{apt_repo_path.lstrip('/')}"
    lines = [
        f"deb [trusted=yes] {repo_url} {dist} {components}",
        f"deb [trusted=yes] {repo_url} {dist}-updates {components}",
        f"deb [trusted=yes] {repo_url} {dist}-security {components}",
    ]

    # Commande pour écrire un sources.list propre via un heredoc
    heredoc_content = "\n".join(lines)
    sources_cmd = (
        "sudo bash -c 'cat >/etc/apt/sources.list <<\"EOF\"\n"
        + heredoc_content
        + "\nEOF\n'"
    )

    # Commande pour auth.conf (si credentials fournis)
    auth_cmd = "true"
    if nexus_user and nexus_pass:
        parsed = urlparse(base_url)
        machine = parsed.hostname or "nexus"
        auth_content = (
            f"machine {machine}\\nlogin {nexus_user}\\npassword {nexus_pass}\\n"
        )
        auth_cmd = (
            "sudo bash -c 'printf \""
            + auth_content.replace("\\", "\\\\").replace('"', '\\"')
            + '" > /etc/apt/auth.conf\''
        )

    full_cmd = (
        f"{sources_cmd} && {auth_cmd} && "
        "sudo apt-get update -y && "
        "sudo touch /etc/nexus_configured_by_bot"
    )

    out = run_ssh_command(vm_ip, 22, username, password, full_cmd)
    if isinstance(out, str) and "Erreur SSH" in out:
        print(f"❌ Erreur configuration APT/Nexus sur {vm_ip} : {out}")
        return False
    return True


def ensure_nexus_and_pkg_manager(
    vm_ip: str, username: str, password: str, vm_name: str
) -> str:
    """
    Étapes automatiques lors du premier contact avec une VM :
    1. Détecter l'OS de la VM.
    2. Installer / vérifier le gestionnaire de paquets.
    3. Configurer ce gestionnaire pour pointer vers Nexus (APT / Choco).
    4. Poser un marqueur dans la VM pour ne pas le refaire.
    Retourne le type d'OS/gestionnaire détecté (LINUX_APT, WINDOWS_CHOCO, UNKNOWN_OS).
    """
    os_type = detect_os_type_remote(vm_ip, username, password)

    # Linux / apt
    if os_type == LINUX_APT:
        if not _linux_marker_exists(vm_ip, username, password):
            ok = _configure_linux_apt_for_nexus(vm_ip, username, password)
            if not ok:
                print(
                    f"❌ Impossible de configurer Nexus sur la VM Linux '{vm_name}'")
        return LINUX_APT

    # Windows / Chocolatey : à implémenter/adapter selon ton infra.
    # Pour l'instant, on renvoie simplement WINDOWS_CHOCO si détecté.
    if os_type == WINDOWS_CHOCO:
        # TODO: Ajouter ici une fonction _configure_windows_choco_for_nexus
        # qui installerait choco si besoin et ajouterait la source Nexus.
        return WINDOWS_CHOCO

    # Fallback
    return DEFAULT_OS_TYPE


def build_install_command(package_name: str, os_type: str) -> str:
    """
    Construit la commande d'installation à exécuter sur la VM, en fonction
    du type d'OS / gestionnaire de paquets.

    Hypothèse : la VM est déjà configurée pour utiliser Nexus comme source
    (apt / choco / yum pointent vers Nexus).
    """
    pkg = package_name.strip()
    if not pkg:
        raise ValueError("Nom de paquet vide")

    if os_type == LINUX_APT:
        # Ubuntu / Debian, avec dépôts apt configurés pour Nexus.
        return f"sudo apt-get update && sudo apt-get install -y {pkg}"

    if os_type == WINDOWS_CHOCO:
        # Windows avec Chocolatey configuré pour utiliser Nexus comme source.
        # À exécuter dans une VM Windows via SSH/WinRM (ici SSH côté projet).
        return f"choco install -y {pkg}"

    # Fallback : on part sur apt-get par défaut.
    return f"sudo apt-get update && sudo apt-get install -y {pkg}"


def resolve_package_name(
    vm_ip: str,
    username: str,
    password: str,
    requested_name: str,
    os_type: str | None = None,
) -> str:
    """
    Essaie de trouver le vrai nom de paquet à partir d'un nom "humain"
    saisi par l'utilisateur, SANS utiliser de LLM.

    Stratégie pour Linux/apt :
      1. Si 'requested_name' est dans ALIAS_PACKAGES, on teste chaque alias
         via `apt-cache show <pkg>` et on retourne le premier qui existe.
      2. Sinon, on utilise `apt-cache search` pour des correspondances sur le nom
         de paquet, et on évite les paquets *-dbg, *-doc, *-dev si possible.
      3. Si rien de mieux n'est trouvé, on renvoie le nom demandé tel quel.
    """
    name = (requested_name or "").strip()
    if not name:
        return requested_name

    # Si on ne connaît pas encore l'OS, le détecter grossièrement
    if os_type is None:
        os_type = detect_os_type_remote(vm_ip, username, password)

    if os_type != LINUX_APT:
        # Pour l'instant, on ne fait la résolution automatique que pour apt.
        return requested_name

    # 1) Alias explicites
    lower = name.lower()
    if lower in ALIAS_PACKAGES:
        for alias_pkg in ALIAS_PACKAGES[lower]:
            check_cmd = f"apt-cache show {alias_pkg} 2>/dev/null || true"
            out = run_ssh_command(vm_ip, 22, username, password, check_cmd)
            if isinstance(out, str) and out.strip():
                return alias_pkg

    # 2) Correspondance exacte de nom de paquet
    candidates: list[str] = []
    cmd_exact = f"apt-cache search -n '^{name}$' 2>/dev/null || true"
    out = run_ssh_command(vm_ip, 22, username, password, cmd_exact)
    if isinstance(out, str):
        for line in out.splitlines():
            line = line.strip()
            if not line:
                continue
            pkg = line.split(" ", 1)[0]
            if pkg:
                candidates.append(pkg)

    # 3) Si rien, élargir la recherche sur le nom de paquet
    if not candidates:
        cmd_loose = f"apt-cache search -n '^{name}.*' 2>/dev/null || true"
        out2 = run_ssh_command(vm_ip, 22, username, password, cmd_loose)
        if isinstance(out2, str):
            for line in out2.splitlines():
                line = line.strip()
                if not line:
                    continue
                pkg = line.split(" ", 1)[0]
                if not pkg:
                    continue
                candidates.append(pkg)

    if not candidates:
        # Rien trouvé, on conserve le nom initial
        return requested_name

    # 4) Filtrer les paquets "bruit" si possible (-dbg, -doc, -dev)
    def is_noise(p: str) -> bool:
        return any(p.endswith(suffix) for suffix in ("-dbg", "-doc", "-docs", "-dev"))

    filtered = [p for p in candidates if not is_noise(p)]
    chosen = (filtered or candidates)[0]
    return chosen


def log_install(
    slack_user_id: str,
    vm_name: str,
    vm_ip: str,
    package_name: str,
    command: str,
    output: str,
) -> str:
    """
    Enregistre dans un fichier texte les opérations d'installation
    (pour servir ensuite de base à la documentation).
    """
    os.makedirs(os.path.dirname(LOG_FILE_PATH) or ".", exist_ok=True)
    timestamp = datetime.now().isoformat()

    entry = (
        f"[{timestamp}]\n"
        f"  user_id   : {slack_user_id}\n"
        f"  vm        : {vm_name} ({vm_ip})\n"
        f"  package   : {package_name}\n"
        f"  command   : {command}\n"
        f"  output    :\n{output.strip()}\n"
        f"{'-' * 60}\n"
    )

    with open(LOG_FILE_PATH, "a", encoding="utf-8") as f:
        f.write(entry)

    return LOG_FILE_PATH


def install_package_on_vm(
    vm_ip: str,
    username: str,
    password: str,
    package_name: str,
    vm_name: str,
    slack_user_id: str,
) -> str:
    """
    Construit la commande d'installation à partir du nom de package,
    s'assure que la VM est bien configurée pour utiliser Nexus comme
    gestionnaire de paquets, exécute la commande via SSH et journalise
    le tout dans un log dédié (qui sert de base à la documentation).
    """
    os_type = ensure_nexus_and_pkg_manager(vm_ip, username, password, vm_name)
    command = build_install_command(package_name, os_type)
    output = run_ssh_command(vm_ip, 22, username, password, command)
    log_install(
        slack_user_id=slack_user_id,
        vm_name=vm_name,
        vm_ip=vm_ip,
        package_name=package_name,
        command=command,
        output=output,
    )
    return output