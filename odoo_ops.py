"""Logique métier : git, pyenv, base de données Odoo."""
import os
import re
import shlex
import subprocess
import tempfile
from pathlib import Path
from typing import Optional


_PSQL_PATH: Optional[str] = None


def _community_path(odoo_path: Optional[str] = None) -> Path:
    """Retourne le chemin du dossier community (core/odoo)."""
    from config import get_odoo_community_path
    if odoo_path:
        return Path(odoo_path).expanduser().resolve()
    return Path(get_odoo_community_path()).expanduser().resolve()


def _enterprise_path(odoo_path: Optional[str] = None) -> Path:
    """Retourne le chemin du dossier enterprise."""
    from config import get_odoo_enterprise_path
    if odoo_path:
        return Path(odoo_path).expanduser().resolve()
    return Path(get_odoo_enterprise_path()).expanduser().resolve()


def _effective_enterprise_path() -> Optional[Path]:
    """Retourne enterprise si configuré et existant, sinon None."""
    from config import get_odoo_enterprise_path
    raw = (get_odoo_enterprise_path() or "").strip()
    if not raw:
        return None
    p = Path(raw).expanduser().resolve()
    return p if p.is_dir() else None


_LOGIN_PATH: Optional[str] = None


def _login_shell_path() -> str:
    """PATH of the user's login shell, computed once per process (zsh -i is slow)."""
    global _LOGIN_PATH
    if _LOGIN_PATH is not None:
        return _LOGIN_PATH
    import time as _time
    cache = Path.home() / "Library" / "Caches" / "Odoo Database Manager" / "login_path"
    try:
        if _time.time() - cache.stat().st_mtime < 86400:
            _LOGIN_PATH = cache.read_text(encoding="utf-8").strip()
            if _LOGIN_PATH:
                return _LOGIN_PATH
    except OSError:
        pass
    extra = f"{Path.home()}/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
    if os.name == "posix":
        try:
            # -i (interactive) est nécessaire pour que zsh charge .zshrc, où l'utilisateur
            # peut ajouter des chemins (ex: ~/.local/bin) ; -l seul ne charge que .zprofile.
            _res = subprocess.run(
                ["/bin/zsh", "-i", "-l", "-c", "echo $PATH"],
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=5,
                env={**os.environ, "PATH": extra}, stdin=subprocess.DEVNULL,
            )
            out = (_res.stdout or "").strip().splitlines()
            if _res.returncode == 0 and out:
                extra = out[-1].strip() + ":" + extra
        except Exception:
            pass
    _LOGIN_PATH = extra
    try:
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(extra, encoding="utf-8")
    except OSError:
        pass
    return extra


def _env_with_path() -> dict:
    """Environnement avec PATH étendu pour l'app (psql, git, etc.)."""
    extra = _login_shell_path()
    e = os.environ.copy()
    e["PATH"] = extra + (":" + e.get("PATH", "") if e.get("PATH") else "")
    # Éviter que PYTHONHOME/PYTHONPATH de l'app packagée (py2app) ne pollue
    # les sous-processus (ex: python3 d'un venv pyenv lancé pour odoo-bin).
    e.pop("PYTHONHOME", None)
    e.pop("PYTHONPATH", None)
    # Variables propres au bundle py2app : transmises au terminal ouvert par `open -a`,
    # elles le cassent (ex: curl qui cherche ses certificats dans l'app).
    for var in ("SSL_CERT_FILE", "SSL_CERT_DIR", "RESOURCEPATH", "EXECUTABLEPATH", "ARGVZERO"):
        e.pop(var, None)
    # Les apps GUI macOS n'ont pas de locale UTF-8 par défaut (contrairement à un
    # shell) : sans ça, `subprocess` en mode texte encode en ASCII et plante sur
    # tout caractère accentué (ex: prompt IA, sortie psql avec des noms accentués).
    e.setdefault("LANG", "en_US.UTF-8")
    e.setdefault("LC_ALL", "en_US.UTF-8")
    e["PYTHONIOENCODING"] = "utf-8"
    return e


def detect_psql_path() -> str:
    """Détecte le chemin psql (sans utiliser la config personnalisée)."""
    import shutil
    env = _env_with_path()
    found = shutil.which("psql", path=env["PATH"])
    if found:
        return found
    for path in ["/opt/homebrew/bin/psql", "/usr/local/bin/psql", "/usr/bin/psql"]:
        if Path(path).exists():
            return path
    pg_app = Path("/Applications/Postgres.app/Contents/Versions")
    if pg_app.exists():
        for v in sorted(pg_app.iterdir(), reverse=True):
            p = v / "bin" / "psql"
            if p.exists():
                return str(p)
    return ""


def _find_psql() -> str:
    """Retourne le chemin de psql (pour l'app .app)."""
    global _PSQL_PATH
    from config import get_psql_path
    custom = get_psql_path()
    if custom and Path(custom).exists():
        return custom
    if _PSQL_PATH:
        return _PSQL_PATH
    import shutil
    env = _env_with_path()
    found = shutil.which("psql", path=env["PATH"])
    if found:
        _PSQL_PATH = found
        return found
    for path in [
        "/opt/homebrew/bin/psql",
        "/usr/local/bin/psql",
        "/usr/bin/psql",
    ]:
        if Path(path).exists():
            _PSQL_PATH = path
            return path
    pg_app = Path("/Applications/Postgres.app/Contents/Versions")
    if pg_app.exists():
        for v in sorted(pg_app.iterdir(), reverse=True):
            p = v / "bin" / "psql"
            if p.exists():
                _PSQL_PATH = str(p)
                return _PSQL_PATH
    _PSQL_PATH = "psql"
    return "psql"


def run_cmd(
    cmd: list[str],
    cwd: Optional[str] = None,
    env: Optional[dict] = None,
    capture: bool = True,
    timeout: int = 300,
) -> tuple[int, str, str]:
    """Exécute une commande et retourne (exit_code, stdout, stderr)."""
    full_env = _env_with_path()
    if env:
        full_env.update(env)
    try:
        result = subprocess.run(
            cmd,
            cwd=cwd,
            env=full_env,
            capture_output=capture,
            text=True, encoding="utf-8", errors="replace",
            timeout=timeout,
        )
        return result.returncode, result.stdout or "", result.stderr or ""
    except subprocess.TimeoutExpired:
        return -1, "", "Timeout"
    except FileNotFoundError:
        return -1, "", f"Command not found: {cmd[0]}"
    except Exception as e:
        return -1, "", str(e)


def run_cmd_streaming(
    cmd: list[str],
    cwd: Optional[str] = None,
    on_output: Optional[callable] = None,
) -> tuple[int, str]:
    """Exécute une commande en diffusant chaque ligne de sortie via on_output au fur et à mesure."""
    env = _env_with_path()
    try:
        proc = subprocess.Popen(
            cmd,
            cwd=cwd,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace",
            bufsize=1,
        )
    except FileNotFoundError:
        msg = f"Command not found: {cmd[0]}"
        if on_output:
            on_output(msg)
        return -1, msg
    except Exception as e:
        if on_output:
            on_output(str(e))
        return -1, str(e)
    lines = []
    for line in proc.stdout:
        line = line.rstrip()
        lines.append(line)
        if on_output and line.strip():
            on_output(line)
    proc.wait()
    return proc.returncode or 0, "\n".join(lines)


def get_pyenv_env(version: str) -> Optional[str]:
    """Retourne le nom de l'environnement pyenv pour la version Odoo."""
    from config import VERSION_CONFIG
    cfg = VERSION_CONFIG.get(version)
    if not cfg:
        return None
    return cfg.get("pyenv")


def _branch_sort_key(name: str) -> tuple:
    """Plus récent d'abord : master, puis versions décroissantes (saas-19.4 > 19.0 > saas-18.4)."""
    if name == "master":
        return (0, ())
    m = re.fullmatch(r"(saas-)?(\d+)(?:\.(\d+))?", name)
    if m:
        major, minor = int(m.group(2)), int(m.group(3) or 0)
        return (1, (-major, -minor, 0 if m.group(1) else 1))
    return (2, (name,))


def get_git_branches(repo_path: str) -> list[str]:
    """Branches locales et distantes (origin/X ramené à X), sans les branches runbot
    internes (staging.*, tmp.*), triées de la plus récente à la plus ancienne."""
    code, out, _ = run_cmd(["git", "branch", "-a", "--format=%(refname:short)"], cwd=repo_path)
    if code != 0:
        return []
    seen: set[str] = set()
    for b in out.splitlines():
        b = b.strip()
        if b.startswith("remotes/"):
            b = b[len("remotes/"):]
        if "/" in b and b.split("/", 1)[0] in ("origin", "upstream"):
            b = b.split("/", 1)[1]
        if not b or b in ("origin", "upstream", "HEAD") or b.startswith(("staging.", "tmp.")):
            continue
        seen.add(b)
    return sorted(seen, key=_branch_sort_key)


def get_current_branch(repo_path: str) -> Optional[str]:
    """Branche actuelle du dépôt."""
    code, out, _ = run_cmd(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=repo_path)
    if code != 0:
        return None
    return out.strip()


def switch_branch(odoo_path: str, branch: str) -> tuple[bool, str]:
    """Passe core et enterprise sur la branche donnée. Retourne (ok, message)."""
    core = _community_path(odoo_path)
    enterprise = _effective_enterprise_path()
    errors = []
    repos = [("core", core)] + ([("enterprise", enterprise)] if enterprise else [])
    for name, path in repos:
        if not path.is_dir():
            continue
        fetch_error = fetch_branch_if_missing(str(path), branch)
        if fetch_error:
            errors.append(f"{name}: {fetch_error}")
            continue
        code, out, err = run_cmd(["git", "checkout", branch], cwd=str(path))
        if code != 0:
            errors.append(f"{name}: {err or out}")
    if errors:
        return False, "Errors:\n" + "\n".join(errors)
    return True, f"core and enterprise switched to {branch}"


def fetch_branch_if_missing(repo_path: str, branch: str) -> Optional[str]:
    """Makes `branch` checkout-able: fetches it from origin when neither it nor origin/<branch> exists
    locally (single-branch or shallow clones), then creates the local branch tracking it.
    Returns an error message, or None."""
    def has(ref: str) -> bool:
        return run_cmd(["git", "rev-parse", "--verify", "--quiet", ref], cwd=repo_path)[0] == 0

    if has(f"refs/heads/{branch}"):
        return None
    # Single-branch clones only track their branch: origin must know this one too (for checkout and pull).
    _, refspecs, _ = run_cmd(["git", "config", "--get-all", "remote.origin.fetch"], cwd=repo_path)
    if "refs/heads/*" not in refspecs and f"refs/heads/{branch}:" not in refspecs:
        run_cmd(["git", "remote", "set-branches", "--add", "origin", branch], cwd=repo_path)
    if not has(f"refs/remotes/origin/{branch}"):
        _, shallow, _ = run_cmd(["git", "rev-parse", "--is-shallow-repository"], cwd=repo_path)
        cmd = ["git", "fetch", "origin", f"+refs/heads/{branch}:refs/remotes/origin/{branch}"]
        if shallow.strip() == "true":
            cmd += ["--depth", "1"]
        code, out, err = run_cmd(cmd, cwd=repo_path, env={"GIT_TERMINAL_PROMPT": "0"}, timeout=1800)
        if code != 0:
            last = (err or out).strip().splitlines()
            return f"cannot fetch {branch} from GitHub ({last[-1] if last else 'error'})"
    code, out, err = run_cmd(["git", "branch", "--track", branch, f"origin/{branch}"], cwd=repo_path)
    if code != 0:
        return (err or out).strip() or f"cannot create the branch {branch}"
    return None


def check_branches_match(odoo_path: str, expected_branch: str) -> tuple[bool, str]:
    """
    Vérifie que core et enterprise sont sur la branche attendue.
    Retourne (ok, message).
    """
    core = _community_path(odoo_path)
    enterprise = _effective_enterprise_path()
    errors = []
    repos = [("core", core)] + ([("enterprise", enterprise)] if enterprise else [])
    for name, path in repos:
        if not path.is_dir():
            continue
        curr = get_current_branch(str(path))
        if curr != expected_branch:
            errors.append(f"{name}: {curr or '?'} (expected: {expected_branch})")
    if errors:
        return False, "Branch mismatch:\n" + "\n".join(errors)
    return True, f"OK - core and enterprise on {expected_branch}"


def check_repos_up_to_date(odoo_path: str) -> tuple[bool, str]:
    """Vérifie si core/enterprise sont à jour par rapport à origin."""
    core = _community_path(odoo_path)
    enterprise = _effective_enterprise_path()
    repos = [("core", core)] + ([("enterprise", enterprise)] if enterprise else [])
    lines: list[str] = []
    all_ok = True
    for name, path in repos:
        if not path or not path.is_dir():
            continue
        fetch_code, _, fetch_err = run_cmd(["git", "fetch", "origin"], cwd=str(path))
        if fetch_code != 0:
            all_ok = False
            lines.append(f"{name}: fetch failed ({fetch_err.strip() or 'error'})")
            continue
        code, out, err = run_cmd(["git", "status", "-sb"], cwd=str(path))
        if code != 0:
            all_ok = False
            lines.append(f"{name}: status failed ({(err or out).strip()})")
            continue
        status_line = (out.splitlines()[0] if out.splitlines() else "").strip()
        if "behind " in status_line:
            all_ok = False
            lines.append(f"{name}: behind ({status_line})")
        elif "ahead " in status_line:
            lines.append(f"{name}: ahead ({status_line})")
        else:
            lines.append(f"{name}: up to date ({status_line or 'OK'})")
    return all_ok, "\n".join(lines) if lines else "No repository configured"


def get_repos_behind_counts(odoo_path: str) -> tuple[bool, dict]:
    """Retourne le nombre de commits de retard pour core/enterprise."""
    core = _community_path(odoo_path)
    enterprise = _effective_enterprise_path()
    repos = [("core", core)] + ([("enterprise", enterprise)] if enterprise else [])
    counts: dict[str, int] = {}
    all_ok = True
    for name, path in repos:
        if not path or not path.is_dir():
            counts[name] = 0
            continue
        fetch_code, _, _ = run_cmd(["git", "fetch", "origin"], cwd=str(path))
        if fetch_code != 0:
            all_ok = False
            counts[name] = 0
            continue
        branch_code, branch_out, _ = run_cmd(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=str(path))
        if branch_code != 0:
            all_ok = False
            counts[name] = 0
            continue
        branch = branch_out.strip()
        count_code, count_out, _ = run_cmd(["git", "rev-list", "--count", f"HEAD..origin/{branch}"], cwd=str(path))
        if count_code != 0:
            all_ok = False
            counts[name] = 0
            continue
        try:
            counts[name] = int((count_out or "0").strip() or "0")
        except ValueError:
            counts[name] = 0
            all_ok = False
    if "enterprise" not in counts:
        counts["enterprise"] = 0
    return all_ok, counts


def pull_core_enterprise(odoo_path: str) -> tuple[bool, str]:
    """Exécute git pull sur core et enterprise (si configuré)."""
    core = _community_path(odoo_path)
    enterprise = _effective_enterprise_path()
    repos = [("core", core)] + ([("enterprise", enterprise)] if enterprise else [])
    lines: list[str] = []
    all_ok = True
    for name, path in repos:
        if not path or not path.is_dir():
            continue
        code, out, err = run_cmd(["git", "pull", "--ff-only"], cwd=str(path))
        if code != 0:
            all_ok = False
            lines.append(f"{name}: pull failed ({(err or out).strip()})")
        else:
            result = (out or "").strip().splitlines()
            lines.append(f"{name}: {result[-1] if result else 'pull OK'}")
    return all_ok, "\n".join(lines) if lines else "No repository configured"


def db_exists(db_name: str) -> bool:
    """Vérifie si la base PostgreSQL existe."""
    psql = _find_psql()
    code, out, _ = run_cmd([psql, "-lqt"])
    if code != 0:
        return False
    dbs = [line.split("|")[0].strip() for line in out.strip().split("\n")]
    return db_name in dbs


def _script_matches_db(text: str, db_name: str) -> bool:
    """Vérifie si le script concerne cette base (DB= ou -d)."""
    esc = re.escape(db_name)
    return bool(
        re.search(rf"DB\s*=\s*['\"]?{esc}", text, re.IGNORECASE | re.MULTILINE)
        or re.search(rf"-d\s+['\"]?{esc}", text)
    )


def _script_filename_matches_db(script_path: Path, db_name: str) -> bool:
    """Vérifie si le nom du fichier correspond : odoo-{db}.sh ou {db}.sh."""
    stem = script_path.stem
    return stem == db_name or stem == f"odoo-{db_name}"


def _find_script_for_db(scripts_dir: Path, db_name: str) -> Optional[Path]:
    """Retourne le chemin du script .sh pour cette base, ou None."""
    for script in scripts_dir.rglob("*.sh"):
        try:
            text = script.read_text(encoding="utf-8")
            if _script_filename_matches_db(script, db_name) or _script_matches_db(text, db_name):
                return script
        except Exception:
            pass
    return None


def get_script_path_for_db(db_name: str) -> Optional[Path]:
    """Retourne le chemin du script pour la base (ex: concert.sh, odoo-mydb.sh)."""
    for scripts_dir in _scripts_search_dirs():
        if scripts_dir.exists():
            found = _find_script_for_db(scripts_dir, db_name)
            if found:
                return found
    return None


def list_scripts_subdirectories(scripts_dir: str) -> list[str]:
    """Liste les sous-dossiers directs d'un dossier scripts (noms uniquement)."""
    root = Path(os.path.expanduser(scripts_dir))
    if not root.is_dir():
        return []
    return sorted(
        item.name
        for item in root.iterdir()
        if item.is_dir() and not item.name.startswith(".")
    )


def _safe_scripts_subdir(name: str) -> Optional[str]:
    """Valide un nom de sous-dossier (pas de traversal)."""
    name = (name or "").strip()
    if not name or name in {".", ".."}:
        return None
    if "/" in name or "\\" in name or name.startswith("."):
        return None
    return name


def get_script_subdirectory(db_name: str) -> Optional[str]:
    """Premier niveau de sous-dossier sous la racine scripts, si le script n'est pas à la racine."""
    path = get_script_path_for_db(db_name)
    if not path:
        return None
    parent = path.parent
    for scripts_dir in _scripts_search_dirs():
        try:
            rel = parent.relative_to(scripts_dir)
        except ValueError:
            continue
        parts = [p for p in rel.parts if p and p != "."]
        if parts:
            return parts[0]
    return None


def quit_warp() -> bool:
    """Ferme Warp via AppleScript. Retourne True si réussi."""
    try:
        res = subprocess.run(
            ["/usr/bin/osascript", "-e", 'tell application "Warp" to quit'],
            capture_output=True,
            timeout=3,
        )
        return res.returncode == 0
    except Exception:
        return False


def _run_command_via_applescript(command: str) -> tuple[bool, str]:
    """Lance une commande dans Terminal.app via AppleScript — pas de fichier temporaire."""
    try:
        escaped = command.replace("\\", "\\\\").replace('"', '\\"')
        script = f'tell application "Terminal" to do script "{escaped}"'
        res = subprocess.run(
            ["/usr/bin/osascript", "-e", script],
            capture_output=True,
            text=True, encoding="utf-8", errors="replace",
            timeout=5,
        )
        if res.returncode == 0:
            return True, "Script launched in Terminal"
        return False, res.stderr or "osascript failed"
    except Exception as e:
        return False, str(e)


def _run_command_via_warp_launch(command: str | list[str], cwd: Optional[str] = None) -> tuple[bool, str]:
    """
    Lance une commande dans Warp via Launch Configuration.
    Écrit dans ~/.warp/launch_configurations/dbmanager.yaml (réutilisé, pas de temp).
    """
    try:
        launch_dir = Path.home() / ".warp" / "launch_configurations"
        launch_dir.mkdir(parents=True, exist_ok=True)
        config_path = launch_dir / "dbmanager.yaml"
        cwd_abs = str(Path(cwd or "~").expanduser().resolve()) if cwd else str(Path.home())
        commands = command if isinstance(command, list) else [command]
        cmds_yaml = []
        for cmd in commands:
            cmd_escaped = cmd.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")
            cmds_yaml.append(f'            - exec: "{cmd_escaped}"')
        commands_yaml = "\n".join(cmds_yaml)
        yaml_content = f'''---
name: dbmanager
windows:
  - tabs:
      - title: Odoo
        layout:
          cwd: "{cwd_abs}"
          commands:
{commands_yaml}
'''
        config_path.write_text(yaml_content, encoding="utf-8")
        res = subprocess.run(
            ["/usr/bin/open", "warp://launch/dbmanager"],
            capture_output=True,
            timeout=5,
        )
        if res.returncode == 0:
            return True, "Script launched in Warp"
        return False, res.stderr.decode() or "open warp:// failed"
    except Exception as e:
        return False, str(e)


def _run_command_via_warp_tab(command: str) -> tuple[bool, str]:
    """
    Lance une commande dans un nouvel onglet Warp si Warp est déjà ouvert.
    Nécessite les permissions d'accessibilité macOS pour System Events.
    """
    try:
        escaped = command.replace("\\", "\\\\").replace('"', '\\"')
        script = f'''
set warpRunning to false
tell application "System Events"
    set warpRunning to exists (process "Warp")
end tell
if warpRunning then
    tell application "Warp" to activate
    tell application "System Events"
        keystroke "t" using command down
        keystroke "{escaped}"
        key code 36
    end tell
    return "ok"
else
    return "not_running"
end if
'''
        res = subprocess.run(
            ["/usr/bin/osascript", "-e", script],
            capture_output=True,
            text=True, encoding="utf-8", errors="replace",
            timeout=5,
        )
        if res.returncode == 0 and (res.stdout or "").strip() == "ok":
            return True, "Script launched in a Warp tab"
        return False, (res.stdout or res.stderr or "Warp is not open").strip()
    except Exception as e:
        return False, str(e)


def _run_command_via_file(command: str, target: str = "Warp") -> tuple[bool, str]:
    """
    Fallback: crée un .command temporaire et l'ouvre avec l'app demandée.
    Warp et Terminal exécutent automatiquement les .command à l'ouverture.
    """
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".command", delete=False, dir=tempfile.gettempdir()
        ) as f:
            cmd_path = f.name
            f.write("#!/bin/bash\ntrap 'cd; rm -f \"$0\"' EXIT\n" + command + "\n")
        os.chmod(cmd_path, 0o755)
        res = subprocess.run(
            ["/usr/bin/open", "-a", target, cmd_path],
            env=_env_with_path(),
            capture_output=True,
            timeout=5,
        )
        if res.returncode == 0:
            return True, f"Script launched in {target}"
        return False, res.stderr.decode() or f"open -a {target} failed"
    except Exception as e:
        return False, str(e)


def _launch_in_terminal(inner: str | list[str], cwd: Optional[str], script_name: Optional[str] = None) -> tuple[bool, str]:
    """Lance une commande dans le terminal configuré (Warp, Terminal, iTerm2...)."""
    from config import get_terminal_app
    app_raw = (get_terminal_app() or "Warp").strip()
    app_l = app_raw.lower().rstrip("/")
    if app_l.endswith(".app"):
        app_l = Path(app_l).stem

    if "warp" in app_l:
        app = "Warp"
        # Le mode "nouvel onglet" envoie une seule ligne : pour plusieurs commandes,
        # on force la launch config Warp (multi exec séparés).
        if not isinstance(inner, list):
            ok, _ = _run_command_via_warp_tab(inner)
            if ok:
                return True, f"Script launched in a Warp tab" + (f" : {script_name}" if script_name else "")
        ok, _ = _run_command_via_warp_launch(inner, cwd)
        if ok:
            return True, f"Script launched in Warp" + (f" : {script_name}" if script_name else "")
        # Warp récent peut ouvrir le .command comme un fichier au lieu de l'exécuter.
        # On évite donc ce fallback pour garantir un lancement de commande.
    elif "terminal" == app_l:
        app = "Terminal"
        term_inner = " && ".join(inner) if isinstance(inner, list) else inner
        ok, _ = _run_command_via_applescript(term_inner)
        if ok:
            return True, f"Script launched in Terminal" + (f" : {script_name}" if script_name else "")
        ok, _ = _run_command_via_file(term_inner, "Terminal")
        if ok:
            return True, f"Script launched in Terminal" + (f" : {script_name}" if script_name else "")
    else:
        app = app_raw
        file_inner = " && ".join(inner) if isinstance(inner, list) else inner
        ok, _ = _run_command_via_file(file_inner, app)
        if ok:
            return True, f"Script launched in {app}" + (f" : {script_name}" if script_name else "")
    if app == "Warp":
        term_inner = " && ".join(inner) if isinstance(inner, list) else inner
        ok, _ = _run_command_via_applescript(term_inner)
        if ok:
            return True, f"Script launched in Terminal (fallback)"
    elif app == "Terminal":
        ok, _ = _run_command_via_warp_launch(inner, cwd)
        if ok:
            return True, f"Script launched in Warp (fallback)"
    final_inner = " && ".join(inner) if isinstance(inner, list) else inner
    ok, _ = _run_command_via_file(final_inner, "Terminal")
    if ok:
        return True, f"Script launched in Terminal (fallback)"
    return False, f"Could not launch in {app}"


def run_script_for_db(
    script_path: Path,
    odoo_root: Optional[str] = None,
    pyenv_env: Optional[str] = None,
) -> tuple[bool, str]:
    """Lance le script dans le terminal configuré."""
    def _scripts_cwd(root_or_community: str) -> str:
        p = Path(root_or_community).expanduser().resolve()
        # Si on reçoit le chemin community (dossier contenant odoo-bin, quel que soit son
        # nom), lancer depuis son dossier parent.
        if (p / "odoo-bin").exists():
            return str(p.parent)
        return str(p)

    def _resolve_pyenv_python(env_name: str) -> Optional[str]:
        try:
            from config import get_pyenv_root
            pyenv_root = Path(get_pyenv_root()).expanduser().resolve()
            py = pyenv_root / "versions" / env_name / "bin" / "python3"
            return str(py) if py.exists() else None
        except Exception:
            return None

    def _ensure_pyenv_override_support(path: Path) -> None:
        """
        Rend les anciens scripts compatibles avec l'override PYENV_ENV.
        Legacy: PYENV_ENV="odoo-${VERSION}"
        New:    PYENV_ENV="${PYENV_ENV:-odoo-${VERSION}}"
        """
        try:
            txt = path.read_text(encoding="utf-8")
        except Exception:
            return
        old = 'PYENV_ENV="odoo-${VERSION}"'
        new = 'PYENV_ENV="${PYENV_ENV:-${PYENV_VERSION:-odoo-${VERSION}}}"'
        modern = 'PYENV_ENV="${PYENV_ENV:-odoo-${VERSION}}"'
        old_py = 'PYTHON="${PYENV_ROOT}/versions/${PYENV_ENV}/bin/python3"'
        new_py = 'PYTHON="${PYTHON:-${PYENV_ROOT}/versions/${PYENV_ENV}/bin/python3}"'
        guard_line = "unset PYENV_VERSION VIRTUAL_ENV"
        export_line = 'export PYENV_VERSION="${PYENV_ENV}"'
        changed = False
        if old in txt:
            txt = txt.replace(old, new)
            changed = True
        elif modern in txt:
            txt = txt.replace(modern, new)
            changed = True
        if old_py in txt:
            txt = txt.replace(old_py, new_py)
            changed = True
        if guard_line not in txt:
            txt = txt.replace("set -euo pipefail\n", f"set -euo pipefail\n{guard_line}\n", 1)
            changed = True
        if export_line not in txt and 'PYENV_ENV="${PYENV_ENV:-${PYENV_VERSION:-odoo-${VERSION}}}"' in txt:
            txt = txt.replace(
                'PYENV_ENV="${PYENV_ENV:-${PYENV_VERSION:-odoo-${VERSION}}}"\n',
                'PYENV_ENV="${PYENV_ENV:-${PYENV_VERSION:-odoo-${VERSION}}}"\nexport PYENV_VERSION="${PYENV_ENV}"\n',
                1,
            )
            changed = True
        if not changed:
            return
        try:
            path.write_text(txt, encoding="utf-8")
        except Exception:
            pass

    from config import get_odoo_community_path
    cwd = _scripts_cwd(odoo_root or get_odoo_community_path())
    script_abs = str(script_path.resolve())
    _ensure_pyenv_override_support(script_path)
    clean_env = "unset VIRTUAL_ENV CONDA_PREFIX PYTHONHOME PYTHONPATH"
    if pyenv_env:
        env_cmd = (
            f"cd {shlex.quote(cwd)} && "
            "unset PYENV_VERSION VIRTUAL_ENV PYTHONHOME PYTHONPATH && "
            "eval \"$(pyenv init -)\" >/dev/null 2>&1 || true && "
            "eval \"$(pyenv virtualenv-init -)\" >/dev/null 2>&1 || true && "
            f"pyenv activate {shlex.quote(pyenv_env)}"
        )
        wait_cmd = "sleep 0.8"
        run_cmd = (
            f"cd {shlex.quote(cwd)} && "
            "unset PYENV_VERSION VIRTUAL_ENV PYTHONHOME PYTHONPATH && "
            f"export PYENV_VERSION={shlex.quote(pyenv_env)} && "
            f"export PYENV_ENV={shlex.quote(pyenv_env)} && "
            f"/bin/bash {shlex.quote(script_abs)}"
        )
        inner = [env_cmd, wait_cmd, run_cmd]
    else:
        inner = f"cd {shlex.quote(cwd)} && {clean_env} && /bin/bash {shlex.quote(script_abs)}"
    return _launch_in_terminal(inner, cwd, script_path.name)


def build_prerequisites_script() -> Path:
    """Génère un script bash de vérification des prérequis et retourne son chemin."""
    from config import get_odoo_community_path, get_odoo_enterprise_path, get_pyenv_root

    pyenv_root = get_pyenv_root() or os.path.expanduser("~/.pyenv")
    community = get_odoo_community_path() or ""
    enterprise = get_odoo_enterprise_path() or ""

    content = f"""#!/bin/bash
echo "======================================"
echo " Prerequisites check - Odoo DB Manager"
echo "======================================"
echo

check_cmd() {{
  if command -v "$1" >/dev/null 2>&1; then
    echo "✓ $1: $(command -v "$1")"
  else
    echo "✗ $1: not found"
  fi
}}

echo "--- Command-line tools ---"
check_cmd git
check_cmd psql
check_cmd createdb
check_cmd dropdb
check_cmd pyenv
check_cmd python3
echo

echo "--- pyenv ---"
PYENV_ROOT={shlex.quote(pyenv_root)}
if [ -d "$PYENV_ROOT/versions" ]; then
  echo "✓ pyenv versions folder found: $PYENV_ROOT/versions"
  ls "$PYENV_ROOT/versions" | sed 's/^/    - /'
else
  echo "✗ pyenv versions folder not found: $PYENV_ROOT/versions"
fi
echo

echo "--- Configured Odoo paths ---"
COMMUNITY={shlex.quote(community)}
ENTERPRISE={shlex.quote(enterprise)}
if [ -n "$COMMUNITY" ] && [ -f "$COMMUNITY/odoo-bin" ]; then
  echo "✓ Odoo Community: $COMMUNITY (odoo-bin found)"
elif [ -n "$COMMUNITY" ]; then
  echo "✗ Odoo Community: $COMMUNITY (odoo-bin not found)"
else
  echo "✗ Odoo Community: not configured (see Settings)"
fi
if [ -n "$ENTERPRISE" ] && [ -d "$ENTERPRISE" ]; then
  echo "✓ Odoo Enterprise: $ENTERPRISE"
else
  echo "○ Odoo Enterprise: not configured (optional)"
fi
echo

echo "--- Terminal apps ---"
for app in "Warp" "Terminal" "iTerm"; do
  if [ -d "/Applications/$app.app" ]; then
    echo "✓ $app.app installed"
  else
    echo "✗ $app.app not found in /Applications"
  fi
done
echo

echo "--- PostgreSQL ---"
if command -v psql >/dev/null 2>&1; then
  if psql -lqt >/dev/null 2>&1; then
    echo "✓ PostgreSQL connection OK"
  else
    echo "✗ Could not connect to PostgreSQL (is the service running?)"
  fi
fi
echo

echo "======================================"
echo " Done. Press Enter to close this window."
read -r _
"""
    tmp = Path(tempfile.gettempdir()) / "odoo_dbmanager_check_prereqs.sh"
    tmp.write_text(content, encoding="utf-8")
    tmp.chmod(0o755)
    return tmp


def run_prerequisites_check_in_terminal() -> tuple[bool, str]:
    """Ouvre le terminal configuré et lance le script de vérification des prérequis."""
    script_path = build_prerequisites_script()
    return _open_in_terminal(f"/bin/bash {shlex.quote(str(script_path))}")


def _open_in_terminal(content: str, cwd: Optional[str] = None) -> tuple[bool, str]:
    """Ouvre une commande dans le terminal configuré."""
    from config import get_terminal_app
    ok, _ = _launch_in_terminal(content, cwd)
    app = get_terminal_app() or "Warp"
    return ok, f"Opened in {app}" if ok else "Could not launch"


def run_odoo_create_in_terminal(
    odoo_path: str,
    db_name: str,
    addons_path: str,
    install_modules: list[str],
    update_modules: list[str],
    pyenv_env: Optional[str],
) -> tuple[bool, str]:
    """Lance la création/mise à jour de la DB dans Warp (comme Connect)."""
    core_path = _community_path(odoo_path)
    odoo_bin = core_path / "odoo-bin"
    if not odoo_bin.exists():
        return False, f"odoo-bin not found: {odoo_bin}"
    python_exe = "python3"
    if pyenv_env:
        from config import get_pyenv_root
        pyenv_root = get_pyenv_root() or os.environ.get("PYENV_ROOT", os.path.expanduser("~/.pyenv"))
        venv_python = Path(pyenv_root) / "versions" / pyenv_env / "bin" / "python3"
        if venv_python.exists():
            python_exe = str(venv_python)
    import shlex
    db_filter = f"^{db_name}$"
    from config import get_db_port
    port = get_db_port(db_name)
    base = f"cd {shlex.quote(str(core_path))} && {python_exe} odoo-bin --addons-path={shlex.quote(addons_path)} --limit-memory-hard 0 --db-filter={shlex.quote(db_filter)} -d {shlex.quote(db_name)} --without-demo=all --dev=xml --http-port={port}"
    if db_exists(db_name):
        base += f" --reinit {','.join(update_modules)}" if update_modules else " --reinit"
    else:
        base += f" -i {','.join(install_modules)}" if install_modules else ""
    return _open_in_terminal(base, cwd=str(core_path))


def run_odoo_in_terminal(
    odoo_path: str,
    db_name: str,
    addons_path: str,
    pyenv_env: Optional[str],
) -> tuple[bool, str]:
    """Lance Odoo dans Warp/Terminal (quand aucun script n'existe)."""
    core_path = _community_path(odoo_path)
    odoo_bin = core_path / "odoo-bin"
    if not odoo_bin.exists():
        return False, f"odoo-bin not found: {odoo_bin}"
    python_exe = "python3"
    if pyenv_env:
        from config import get_pyenv_root
        pyenv_root = get_pyenv_root() or os.environ.get("PYENV_ROOT", os.path.expanduser("~/.pyenv"))
        venv_python = Path(pyenv_root) / "versions" / pyenv_env / "bin" / "python3"
        if venv_python.exists():
            python_exe = str(venv_python)
    import shlex
    from config import get_db_port
    db_filter = f"^{db_name}$"
    port = get_db_port(db_name)
    cmd = f"cd {shlex.quote(str(core_path))} && {python_exe} odoo-bin --addons-path={shlex.quote(addons_path)} --limit-memory-hard 0 --db-filter={shlex.quote(db_filter)} -d {shlex.quote(db_name)} --without-demo=all --http-port={port}"
    return _open_in_terminal(cmd, cwd=str(core_path))


def _parse_shell_var_line(line: str, var_name: str) -> Optional[str]:
    """Lit une affectation shell exacte (pas PYENV_VERSION quand var_name=VERSION)."""
    line = line.strip()
    if not re.match(rf"^(?:export\s+)?{var_name}\s*=", line, re.IGNORECASE):
        return None
    m = re.match(rf"^(?:export\s+)?{var_name}\s*=\s*(.+)$", line, re.IGNORECASE)
    if not m:
        return None
    raw = m.group(1).strip()
    if not raw:
        return None
    if (raw.startswith('"') and raw.endswith('"')) or (raw.startswith("'") and raw.endswith("'")):
        return raw[1:-1]
    return raw.split("#", 1)[0].strip().strip('"').strip("'")


def _parse_script_for_db(scripts_dir: Path, db_name: str) -> tuple[Optional[str], Optional[str]]:
    """Parse les scripts .sh pour trouver VERSION et BRANCH. Retourne (version, branch)."""
    for script in scripts_dir.rglob("*.sh"):
        try:
            text = script.read_text(encoding="utf-8")
            if not _script_filename_matches_db(script, db_name) and not _script_matches_db(text, db_name):
                continue
            version, branch = None, None
            for line in text.replace("\r", "\n").split("\n")[:40]:
                v = _parse_shell_var_line(line, "VERSION")
                if v is not None:
                    version = v
                b = _parse_shell_var_line(line, "BRANCH")
                if b is not None:
                    branch = b
            if version or branch:
                if not version and branch:
                    version = "19" if "19" in branch else "18"
                return (version or None, branch)
        except Exception:
            pass
    return (None, None)


def _scripts_search_dirs() -> list[Path]:
    """Dossiers où chercher les scripts : config + ~/odoo/scripts + projet/scripts + à côté du .app."""
    from config import get_odoo_path, get_scripts_paths
    import sys
    dirs: list[Path] = []
    seen: set[str] = set()

    def _add(p: Path) -> None:
        sp = str(p.resolve())
        if p.exists() and sp not in seen:
            dirs.append(p)
            seen.add(sp)

    for p in get_scripts_paths():
        _add(Path(p))
    # Fallback : ~/odoo/scripts (structure courante)
    odoo_scripts = Path(get_odoo_path()) / "scripts"
    _add(odoo_scripts)
    project_scripts = Path(__file__).resolve().parent / "scripts"
    _add(project_scripts)
    if getattr(sys, "frozen", False):
        exe = Path(sys.executable).resolve()
        for parent in exe.parents:
            _add(parent / "scripts")
            if parent.name.endswith(".app"):
                _add(parent.parent / "scripts")
                _add(parent.parent.parent / "scripts")
                break
    return dirs


def get_db_version(db_name: str) -> Optional[str]:
    """Libellé affiché dans l'UI : BRANCH si présente, sinon VERSION du script."""
    for scripts_dir in _scripts_search_dirs():
        if scripts_dir.exists():
            version, branch = _parse_script_for_db(scripts_dir, db_name)
            if branch:
                return branch
            if version:
                return version
    return None


def get_db_version_and_branch(db_name: str) -> tuple[Optional[str], Optional[str]]:
    """Retourne (version, branch) pour une base. Version 19/saas-19 -> odoo-19, 18/saas-18 -> odoo-18."""
    for scripts_dir in _scripts_search_dirs():
        if scripts_dir.exists():
            version, branch = _parse_script_for_db(scripts_dir, db_name)
            if version or branch:
                if not version and branch:
                    version = "19" if ("19" in branch or branch.startswith("saas-19")) else "18"
                if version and not branch:
                    branch = "19.0" if version == "19" else "18.0"
                return (version, branch)
    return (None, None)


def list_databases() -> list[str]:
    """Liste toutes les bases PostgreSQL (hors template0, template1, postgres)."""
    psql = _find_psql()
    code, out, _ = run_cmd([psql, "-lqt"])
    if code != 0:
        return []
    exclude = {"template0", "template1", "postgres"}
    result = []
    for line in out.strip().split("\n"):
        name = line.split("|")[0].strip()
        if name and name not in exclude:
            result.append(name)
    return sorted(result)


def get_all_running_odoo_dbs() -> list[str]:
    """Retourne la liste des bases dont Odoo tourne actuellement."""
    result: list[str] = []
    try:
        import psutil
        for proc in psutil.process_iter(["cmdline"]):
            try:
                cmdline = proc.info.get("cmdline") or []
                cmdstr = " ".join(cmdline) if isinstance(cmdline, list) else str(cmdline)
                if "odoo-bin" not in cmdstr and "odoo.py" not in cmdstr:
                    continue
                m = re.search(r"[\s-]-d\s+(\S+)", cmdstr)
                if not m:
                    m = re.search(r"[\s-]-database[= ](\S+)", cmdstr)
                if m and m.group(1) not in result:
                    result.append(m.group(1))
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass
    except (ImportError, PermissionError):
        code, out, _ = run_cmd(["/usr/bin/ps", "-A", "-o", "pid,command"])
        if code != 0:
            return sorted(result)
        for line in out.split("\n"):
            if "odoo-bin" not in line and "odoo.py" not in line:
                continue
            m = re.search(r"[\s-]-d\s+(\S+)", line) or re.search(r"[\s-]-database[= ](\S+)", line)
            if m and m.group(1) not in result:
                result.append(m.group(1))
    return sorted(result)


def get_running_odoo_db() -> Optional[str]:
    """Retourne le nom de la base utilisée par Odoo s'il tourne, sinon None."""
    # psutil fonctionne depuis l'app .app (ps peut échouer en sandbox)
    try:
        import psutil
        for proc in psutil.process_iter(["pid", "cmdline"]):
            try:
                cmdline = proc.info.get("cmdline") or []
                cmdstr = " ".join(cmdline) if isinstance(cmdline, list) else str(cmdline)
                if "odoo-bin" not in cmdstr and "odoo.py" not in cmdstr:
                    continue
                m = re.search(r"[\s-]-d\s+(\S+)", cmdstr)
                if m:
                    return m.group(1)
                m = re.search(r"[\s-]-database[= ](\S+)", cmdstr)
                if m:
                    return m.group(1)
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass
    except (ImportError, PermissionError):
        pass
    # Fallback ps (peut échouer depuis .app)
    code, out, _ = run_cmd(["/usr/bin/ps", "-A", "-o", "pid,command"])
    if code != 0:
        return None
    for line in out.split("\n"):
        if "odoo-bin" in line or "odoo.py" in line:
            m = re.search(r"[\s-]-d\s+(\S+)", line)
            if m:
                return m.group(1)
            m = re.search(r"[\s-]-database[= ](\S+)", line)
            if m:
                return m.group(1)
    return None


def stop_odoo_server(db_name: str) -> tuple[bool, str]:
    """Arrête Odoo pour la base (équivalent Ctrl+C). Retourne (ok, message)."""
    pids: list[int] = []
    try:
        import psutil
        for proc in psutil.process_iter(["pid", "cmdline"]):
            try:
                cmdline = proc.info.get("cmdline") or []
                cmdstr = " ".join(cmdline) if isinstance(cmdline, list) else str(cmdline)
                if ("odoo-bin" not in cmdstr and "odoo.py" not in cmdstr) or db_name not in cmdstr:
                    continue
                m = re.search(r"[\s-]-d\s+(\S+)", cmdstr) or re.search(r"[\s-]-database[= ](\S+)", cmdstr)
                if m and m.group(1) == db_name:
                    pids.append(proc.info["pid"])
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass
    except (ImportError, PermissionError):
        code, out, _ = run_cmd(["/usr/bin/ps", "-A", "-o", "pid,command"])
        if code != 0:
            return False, "Could not list processes"
        for line in out.split("\n"):
            if ("odoo-bin" not in line and "odoo.py" not in line) or db_name not in line:
                continue
            m = re.search(r"[\s-]-d\s+(\S+)", line) or re.search(r"[\s-]-database[= ](\S+)", line)
            if m and m.group(1) == db_name:
                pid_m = re.match(r"^\s*(\d+)", line)
                if pid_m:
                    pids.append(int(pid_m.group(1)))
    if not pids:
        return False, f"No Odoo process for {db_name}"
    import signal
    for pid in pids:
        try:
            os.kill(pid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError) as e:
            return False, str(e)
    return True, f"Odoo stopped for {db_name}"


def restart_odoo_server(db_name: str, odoo_path: Optional[str] = None) -> tuple[bool, str]:
    """
    Redémarre Odoo pour une base : stop immédiat puis relance sans attente artificielle.
    Privilégie le script .sh de la base, sinon fallback sur lancement direct.
    """
    from config import get_odoo_community_path, get_pyenv_for_branch, get_pyenv_global_env

    root = odoo_path or get_odoo_community_path()
    ok_stop, msg_stop = stop_odoo_server(db_name)
    if not ok_stop and not msg_stop.startswith("No Odoo process for "):
        return False, msg_stop

    script_path = get_script_path_for_db(db_name)
    forced_env = get_pyenv_global_env() or None
    if script_path:
        ok, msg = run_script_for_db(script_path, odoo_root=root, pyenv_env=forced_env)
        if ok:
            return True, f"{db_name} restarted (script)"
        return False, msg

    version, branch = get_db_version_and_branch(db_name)
    version = version or "19"
    branch = branch or ("19.0" if version == "19" else "18.0")

    pyenv = get_pyenv_global_env() or (f"odoo-{version}" if version in ("18", "19") else get_pyenv_for_branch(branch))
    ok_switch, msg_switch = switch_branch(root, branch)
    if not ok_switch:
        return False, msg_switch

    addons = build_addons_path(root, [])
    ok_run, msg_run = run_odoo_in_terminal(root, db_name, addons, pyenv)
    if ok_run:
        return True, f"{db_name} restarted"
    return False, msg_run


def _find_dropdb() -> str:
    """Retourne le chemin de dropdb (même répertoire que psql)."""
    psql = _find_psql()
    if "/" in psql:
        d = Path(psql).parent / "dropdb"
        if d.exists():
            return str(d)
    return "dropdb"


def delete_db_complete(db_name: str) -> tuple[bool, str]:
    """Supprime la base (dropdb), le script .sh et arrête Odoo si en cours."""
    stop_odoo_server(db_name)
    dropdb = _find_dropdb()
    code, out, err = run_cmd([dropdb, db_name])
    combined = (out + " " + err).lower()
    if code != 0 and "does not exist" not in combined and "n'existe pas" not in combined:
        return False, f"dropdb: {err or out}"
    script_path = get_script_path_for_db(db_name)
    if script_path and script_path.exists():
        try:
            script_path.unlink()
        except OSError as e:
            return False, f"Script not deleted: {e}"
    return True, f"{db_name} deleted (DB + script)"


def _find_createdb() -> str:
    """Retourne le chemin de createdb (même répertoire que psql)."""
    psql = _find_psql()
    if "/" in psql:
        c = Path(psql).parent / "createdb"
        if c.exists():
            return str(c)
    return "createdb"


def _terminate_db_connections(db_name: str) -> None:
    """Coupe les connexions Postgres actives sur une base (nécessaire pour createdb -T)."""
    psql = _find_psql()
    run_cmd([
        psql, "-d", "postgres", "-c",
        f"SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
        f"WHERE datname = '{db_name}' AND pid <> pg_backend_pid();",
    ])


def duplicate_database(source_db: str, new_db: str, copy_filestore: bool = True) -> tuple[bool, str]:
    """Duplique une base Postgres (copie exacte) + filestore (sauf copy_filestore=False) + script de lancement."""
    import shutil
    import time

    if not db_exists(source_db):
        return False, f"Database {source_db} does not exist."
    if db_exists(new_db):
        return False, f"Database {new_db} already exists."

    stop_odoo_server(source_db)
    _terminate_db_connections(source_db)
    time.sleep(0.5)

    createdb = _find_createdb()
    code, out, err = run_cmd([createdb, "-T", source_db, new_db], timeout=1800)
    if code != 0:
        combined = (out + " " + err).lower()
        if "being accessed by other users" in combined:
            # Une connexion s'est rouverte entre le terminate et le createdb : on retente une fois.
            _terminate_db_connections(source_db)
            time.sleep(0.5)
            code, out, err = run_cmd([createdb, "-T", source_db, new_db], timeout=1800)
        if code != 0:
            combined = (out + " " + err).lower()
            if "being accessed by other users" in combined:
                return False, f"Could not duplicate {source_db}: close all active connections (Odoo, psql, pgAdmin…) and try again."
            return False, f"createdb: {err or out}"

    messages = [f"✓ Database {new_db} created (exact copy of {source_db})"]

    src_filestore = get_default_filestore_dir(source_db)
    if not copy_filestore:
        messages.append("○ Filestore not copied")
    elif src_filestore.is_dir():
        dest_filestore = get_default_filestore_dir(new_db)
        try:
            dest_filestore.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(src_filestore, dest_filestore, dirs_exist_ok=True)
            messages.append("✓ Filestore copied")
        except OSError as e:
            messages.append(f"✗ Filestore copy failed: {e}")
    else:
        messages.append("○ No filestore found for the source database")

    src_script = get_script_path_for_db(source_db)
    if src_script and src_script.exists():
        try:
            new_script_path = src_script.parent / f"odoo-{new_db}.sh"
            text = src_script.read_text(encoding="utf-8")
            text, n = re.subn(r"^DB=.*$", f"DB={new_db}", text, count=1, flags=re.MULTILINE)
            if n == 0:
                messages.append("✗ Script copied but DB variable not found; check it manually")
            new_script_path.write_text(text, encoding="utf-8")
            new_script_path.chmod(0o755)
            messages.append(f"✓ Script duplicated ({new_script_path.name})")
        except OSError as e:
            messages.append(f"✗ Script copy failed: {e}")
    else:
        messages.append("○ No script found for the source database")

    return True, " • ".join(messages)


def get_default_filestore_dir(db_name: str) -> Path:
    """Retourne le dossier filestore par défaut d'Odoo pour une base donnée."""
    import platform
    home = Path.home()
    if platform.system() == "Darwin":
        base = home / "Library" / "Application Support" / "Odoo" / "filestore"
    else:
        base = home / ".local" / "share" / "Odoo" / "filestore"
    return base / db_name


# Commandes de "sanitize" (cf. procédure de nettoyage des dumps SaaS/Odoo.sh).
SANITIZE_STATEMENTS: list[tuple[str, str]] = [
    ("Database UUID", "UPDATE ir_config_parameter SET value='trululu' WHERE key='database.uuid';"),
    ("Mail servers deleted", "DELETE FROM ir_mail_server;"),
    ("Crons disabled", "UPDATE ir_cron SET active='False';"),
    ("Admin login/password", "UPDATE res_users SET login='admin', password='admin' WHERE id=2;"),
    ("Expiration date", "UPDATE ir_config_parameter SET value='2200-12-12' WHERE key='database.expiration_date';"),
    ("Report URL deleted", "DELETE FROM ir_config_parameter WHERE key = 'report.url';"),
    ("Enterprise code deleted", "DELETE FROM ir_config_parameter WHERE key = 'database.enterprise_code';"),
    ("Mail servers disabled", "UPDATE ir_mail_server SET active = 'f';"),
    ("Push notifications disabled", "DELETE FROM ir_config_parameter WHERE key IN ('ocn.ocn_push_notification','odoo_ocn.project_id', 'ocn.uuid');"),
    ("SaaS modules uninstalled", "UPDATE ir_module_module SET state='uninstalled' WHERE name ilike '%saas%';"),
    ("SaaS views deleted", "DELETE FROM ir_ui_view WHERE name ilike '%saas%';"),
    ("Admin reactivated", "UPDATE res_users SET active='t' WHERE id=2;"),
]


# Anonymisation d'une COPIE de base (exactement le même SQL que claude-sandbox --pg-copy, à garder
# synchronisé) : chaque contact est réécrit sur place ("Contact 123", contact123@example.com, sans
# téléphone, adresse, TVA, notes ni photo) pour que factures, devis et leads restent valides ;
# utilisateurs, CRM, chatter, RH (dont hr_version en 19.3+), helpdesk, paiements… aussi. Puis une
# passe générique, quelle que soit la version : toute colonne texte dont la valeur entière est
# encore un vrai nom, email, adresse, téléphone, IBAN ou n° d'identité reçoit la valeur anonymisée.
# À lancer en une transaction, AVANT le sanitize. Sortie : nombre de contacts anonymisés, puis
# "<fuites><TAB><mentions>" : fuites = 0 ou les colonnes qui gardent une vraie valeur (refus),
# mentions = les colonnes de texte libre qui citent encore un vrai nom (avertissement).
ANONYMIZE_SQL = r"""-- Anonymize a COPY of an Odoo database (the same SQL as claude-sandbox --pg-copy:
-- keep both in sync).
-- Every contact is rewritten in place ("Contact 123", contact123@example.com,
-- no phone, address, VAT, notes or picture): invoices, quotes, leads… keep
-- working (amounts, products, states), but nothing personal is left. Your own
-- companies are kept. Tables and columns missing in a given Odoo version are
-- skipped. Run as one transaction, before the sanitize statements.

SET client_min_messages = warning;

CREATE FUNCTION pg_temp.col_type(t text, c text) RETURNS text AS $$
  SELECT data_type FROM information_schema.columns
  WHERE table_schema = 'public' AND table_name = t AND column_name = c $$ LANGUAGE sql;

CREATE FUNCTION pg_temp.col_required(t text, c text) RETURNS boolean AS $$
  SELECT is_nullable = 'NO' FROM information_schema.columns
  WHERE table_schema = 'public' AND table_name = t AND column_name = c $$ LANGUAGE sql;

CREATE FUNCTION pg_temp.has_tab(t text) RETURNS boolean AS $$
  SELECT EXISTS (SELECT 1 FROM information_schema.tables
                 WHERE table_schema = 'public' AND table_name = t AND table_type = 'BASE TABLE') $$ LANGUAGE sql;

-- anon(table, column, SQL expression or NULL, condition): only if the column
-- exists; a translatable (jsonb) column gets {"en_US": value}.
CREATE FUNCTION pg_temp.anon(t text, c text, expr text, cond text DEFAULT 'true') RETURNS void AS $$
DECLARE typ text := pg_temp.col_type(t, c);
BEGIN
  IF typ IS NULL THEN RETURN; END IF;
  -- A required column can't be emptied: random text instead (or left alone).
  IF expr IS NULL AND pg_temp.col_required(t, c) THEN
    IF typ NOT IN ('character varying', 'text') THEN RETURN; END IF;
    expr := 'md5(random()::text || clock_timestamp()::text)';
  END IF;
  IF expr IS NOT NULL AND typ = 'jsonb' THEN expr := format('jsonb_build_object(''en_US'', %s)', expr); END IF;
  BEGIN
    EXECUTE format('UPDATE %I SET %I = %s WHERE %s', t, c, coalesce(expr, 'NULL'), cond);
  EXCEPTION WHEN check_violation OR not_null_violation THEN
    -- A constraint wants a value here (e.g. a notification needs an address):
    -- random text then, only on the rows that have one.
    IF expr IS NOT NULL OR typ NOT IN ('character varying', 'text') THEN RAISE; END IF;
    EXECUTE format('UPDATE %I SET %I = md5(random()::text || clock_timestamp()::text) WHERE %s AND %I IS NOT NULL',
                   t, c, cond, c);
  END;
EXCEPTION WHEN undefined_column OR undefined_table THEN NULL; -- condition on a column this version lacks
END $$ LANGUAGE plpgsql;

CREATE FUNCTION pg_temp.nulls(t text, cols text[], cond text DEFAULT 'true') RETURNS void AS $$
DECLARE c text;
BEGIN
  FOREACH c IN ARRAY cols LOOP PERFORM pg_temp.anon(t, c, NULL, cond); END LOOP;
END $$ LANGUAGE plpgsql;

CREATE FUNCTION pg_temp.wipe(t text) RETURNS void AS $$
BEGIN
  IF pg_temp.has_tab(t) THEN EXECUTE format('DELETE FROM %I', t); END IF;
END $$ LANGUAGE plpgsql;

-- Kept as is: your companies' own partners, OdooBot, and the technical
-- partners installed by Odoo modules (AI agents, public user…), but not the
-- admin's, often a real person.
CREATE TEMP TABLE csb_keep AS
  SELECT partner_id AS id FROM res_company WHERE partner_id IS NOT NULL
  UNION SELECT partner_id FROM res_users WHERE id = 1 AND partner_id IS NOT NULL
  UNION SELECT res_id FROM ir_model_data
         WHERE model = 'res.partner' AND module IN (SELECT name FROM ir_module_module WHERE state = 'installed')
           AND NOT (module = 'base' AND name = 'partner_admin');
DO $$ BEGIN
  IF pg_temp.col_type('ai_agent', 'partner_id') IS NOT NULL THEN
    INSERT INTO csb_keep SELECT partner_id FROM ai_agent WHERE partner_id IS NOT NULL;
  END IF;
  IF pg_temp.col_type('chatbot_script', 'operator_partner_id') IS NOT NULL THEN
    INSERT INTO csb_keep SELECT operator_partner_id FROM chatbot_script WHERE operator_partner_id IS NOT NULL;
  END IF;
END $$;

-- The contacts' real names, read before anonymizing: to rewrite them where a
-- free-text line mentions its own customer (invoice, quote, purchase lines).
CREATE TEMP TABLE csb_old AS
  SELECT id, name, commercial_partner_id FROM res_partner
  WHERE id NOT IN (SELECT id FROM csb_keep) AND length(name) >= 3;

-- The real values (names, emails, addresses, phones, IBANs, IDs), read before
-- anonymizing. After the column by column pass below, any text column of the
-- database still holding one of them as its whole value (a column renamed or
-- added in this Odoo version) gets the anonymized value. Then the check hunts
-- for a random sample of them inside free text.
CREATE TEMP TABLE csb_terms (term text, kind text, pid integer, sample boolean, new text);
CREATE FUNCTION pg_temp.terms(kind text, q text) RETURNS void AS $$
BEGIN
  -- Values already anonymized (a database anonymized again) are not real ones.
  EXECUTE format('INSERT INTO csb_terms (term, kind, pid, sample)
                  SELECT t, %L, pid::integer, row_number() OVER (ORDER BY random()) <= 60
                  FROM (SELECT DISTINCT ON (lower(trim(t::text))) lower(trim(t::text)) AS t, pid
                        FROM (%s) s(t, pid) ORDER BY lower(trim(t::text)), pid) d
                  WHERE length(t) >= 6 AND t !~ %L AND t !~ %L', kind, q,
                 '@example\.com$',
                 '^(contact|company|employee|applicant|lead|attendee|event|guest|chat|bank line|anonymized|anon)( ?[lm]?[0-9]+)?$');
EXCEPTION WHEN undefined_column OR undefined_table THEN NULL;
END $$ LANGUAGE plpgsql;
SELECT pg_temp.terms('name', $q$SELECT name, id FROM res_partner WHERE id NOT IN (SELECT id FROM csb_keep) AND name LIKE '% %' AND length(name) >= 8$q$);
SELECT pg_temp.terms('email', $q$SELECT email, id FROM res_partner WHERE id NOT IN (SELECT id FROM csb_keep) AND email LIKE '%@%'$q$);
SELECT pg_temp.terms('other', $q$SELECT street, id FROM res_partner WHERE id NOT IN (SELECT id FROM csb_keep) AND street ~ '[0-9]' AND length(street) >= 8$q$);
SELECT pg_temp.terms('other', $q$SELECT phone_sanitized, id FROM res_partner WHERE id NOT IN (SELECT id FROM csb_keep) AND length(phone_sanitized) >= 9$q$);
SELECT pg_temp.terms('other', $q$SELECT phone, id FROM res_partner WHERE id NOT IN (SELECT id FROM csb_keep) AND length(phone) >= 9$q$);
SELECT pg_temp.terms('other', $q$SELECT sanitized_account_number, NULL FROM res_partner_bank WHERE length(sanitized_account_number) >= 8$q$);
SELECT pg_temp.terms('other', $q$SELECT sanitized_acc_number, NULL FROM res_partner_bank WHERE length(sanitized_acc_number) >= 8$q$);
SELECT pg_temp.terms('name', $q$SELECT name, NULL FROM hr_employee WHERE name LIKE '% %'$q$);
SELECT pg_temp.terms('name', $q$SELECT legal_name, NULL FROM hr_employee WHERE legal_name LIKE '% %'$q$);
SELECT pg_temp.terms('email', $q$SELECT private_email, NULL FROM hr_employee WHERE private_email LIKE '%@%'$q$);
SELECT pg_temp.terms('other', $q$SELECT private_phone, NULL FROM hr_employee WHERE length(private_phone) >= 9$q$);
SELECT pg_temp.terms('other', $q$SELECT identification_id, NULL FROM hr_employee$q$);
SELECT pg_temp.terms('other', $q$SELECT identification_id, NULL FROM hr_version$q$);
SELECT pg_temp.terms('other', $q$SELECT passport_id, NULL FROM hr_version$q$);
SELECT pg_temp.terms('other', $q$SELECT private_street, NULL FROM hr_version WHERE private_street ~ '[0-9]'$q$);
SELECT pg_temp.terms('name', $q$SELECT partner_name, NULL FROM hr_applicant WHERE partner_name LIKE '% %'$q$);
SELECT pg_temp.terms('email', $q$SELECT email_from, NULL FROM hr_applicant WHERE email_from LIKE '%@%'$q$);
SELECT pg_temp.terms('name', $q$SELECT contact_name, NULL FROM crm_lead WHERE contact_name LIKE '% %'$q$);
SELECT pg_temp.terms('email', $q$SELECT email_from, NULL FROM crm_lead WHERE email_from LIKE '%@%'$q$);
-- …except what is kept on purpose: any value of your own companies' partners
-- (an employee's contact often shares the company's address or phone).
DELETE FROM csb_terms t USING res_partner k
 WHERE k.id IN (SELECT id FROM csb_keep)
   AND (strpos(lower(k.name), t.term) > 0
        OR t.term IN (SELECT lower(trim(value)) FROM jsonb_each_text(to_jsonb(k))));

DO $$
DECLARE
  p  text := 'id NOT IN (SELECT id FROM csb_keep)';
  r  record;
BEGIN
  -- Contacts -----------------------------------------------------------------
  PERFORM pg_temp.anon('res_partner', 'name', 'CASE WHEN is_company THEN ''Company '' ELSE ''Contact '' END || id', p);
  PERFORM pg_temp.anon('res_partner', 'display_name', 'name', p);
  PERFORM pg_temp.anon('res_partner', 'complete_name', 'name', p);
  PERFORM pg_temp.anon('res_partner', 'email', '''contact'' || id || ''@example.com''', p);
  PERFORM pg_temp.anon('res_partner', 'email_normalized', '''contact'' || id || ''@example.com''', p);
  PERFORM pg_temp.nulls('res_partner', ARRAY['phone', 'mobile', 'phone_sanitized', 'street', 'street2', 'zip',
    'city', 'state_id', 'vat', 'company_registry', 'comment', 'website', 'ref', 'function', 'title', 'barcode',
    'signup_token', 'signup_type', 'signup_expiration', 'partner_latitude', 'partner_longitude',
    'commercial_company_name', 'company_name', 'ocn_token', 'peppol_endpoint', 'l10n_be_ssin',
    'contact_address_complete', 'additional_identifiers', 'sale_warn_msg', 'purchase_warn_msg',
    'invoice_warn_msg', 'picking_warn_msg'], p);
  -- Bank accounts: acc_number up to 19.2, account_number from 19.3.
  PERFORM pg_temp.anon('res_partner_bank', 'acc_number', '''ANON'' || id');
  PERFORM pg_temp.anon('res_partner_bank', 'sanitized_acc_number', '''ANON'' || id');
  PERFORM pg_temp.anon('res_partner_bank', 'account_number', '''ANON'' || id');
  PERFORM pg_temp.anon('res_partner_bank', 'sanitized_account_number', '''ANON'' || id');
  PERFORM pg_temp.nulls('res_partner_bank', ARRAY['acc_holder_name', 'holder_name', 'note', 'street', 'street2',
    'zip', 'city', 'state_id']);

  -- Users (not OdooBot; admin gets admin/admin from the sanitize) -------------
  PERFORM pg_temp.anon('res_users', 'login', '''user'' || id', 'id > 2');
  PERFORM pg_temp.nulls('res_users', ARRAY['signature', 'totp_secret', 'oauth_uid', 'oauth_access_token']);
  PERFORM pg_temp.nulls('res_users', ARRAY['password'], 'id > 2');
  PERFORM pg_temp.wipe('res_users_apikeys');
  PERFORM pg_temp.wipe('res_users_log');
  PERFORM pg_temp.wipe('res_device_log');
  PERFORM pg_temp.wipe('res_device');
  PERFORM pg_temp.wipe('auth_totp_device');

  -- CRM, sales, invoicing, purchase ---------------------------------------
  PERFORM pg_temp.anon('crm_lead', 'name', '''Lead '' || id');
  PERFORM pg_temp.anon('crm_lead', 'contact_name', '''Contact L'' || id', 'contact_name IS NOT NULL');
  PERFORM pg_temp.anon('crm_lead', 'partner_name', '''Company L'' || id', 'partner_name IS NOT NULL');
  PERFORM pg_temp.anon('crm_lead', 'email_from', '''lead'' || id || ''@example.com''', 'email_from IS NOT NULL');
  PERFORM pg_temp.anon('crm_lead', 'email_normalized', '''lead'' || id || ''@example.com''', 'email_normalized IS NOT NULL');
  PERFORM pg_temp.nulls('crm_lead', ARRAY['email_cc', 'phone', 'mobile', 'phone_sanitized', 'street', 'street2',
    'zip', 'city', 'website', 'description', 'function', 'referred', 'reveal_ip', 'email_domain_criterion']);
  PERFORM pg_temp.nulls('sale_order', ARRAY['note', 'client_order_ref', 'signed_by', 'signature', 'access_token']);
  PERFORM pg_temp.nulls('account_move', ARRAY['narration', 'ref', 'payment_reference', 'access_token',
    'invoice_partner_display_name']);
  PERFORM pg_temp.nulls('purchase_order', ARRAY['notes', 'note', 'partner_ref', 'access_token']);
  -- Payment term lines repeat the invoice's reference and payment reference.
  PERFORM pg_temp.anon('account_move_line', 'name', NULL, 'display_type = ''payment_term''');
  PERFORM pg_temp.anon('account_bank_statement_line', 'payment_ref', '''Bank line '' || id', 'payment_ref IS NOT NULL');
  PERFORM pg_temp.nulls('account_bank_statement_line', ARRAY['partner_name', 'account_number', 'transaction_details']);
  PERFORM pg_temp.nulls('account_payment', ARRAY['memo', 'payment_reference']);
  -- Free-text lines naming their own customer: the real name becomes the new one.
  FOR r IN SELECT * FROM (VALUES ('account_move_line', 'partner_id'), ('sale_order_line', 'order_partner_id'),
                                 ('purchase_order_line', 'partner_id')) v(t, pc)
  LOOP
    IF pg_temp.col_type(r.t, r.pc) IS NOT NULL AND pg_temp.col_type(r.t, 'name') IN ('text', 'character varying') THEN
      -- The line's contact, then its company.
      EXECUTE format('UPDATE %1$I l SET name = replace(l.name, o.name, n.name) FROM csb_old o JOIN res_partner n ON n.id = o.id
                      WHERE l.%2$I = o.id AND strpos(l.name, o.name) > 0', r.t, r.pc);
      EXECUTE format('UPDATE %1$I l SET name = replace(l.name, o.name, n.name) FROM csb_old lp
                      JOIN csb_old o ON o.id = lp.commercial_partner_id JOIN res_partner n ON n.id = o.id
                      WHERE l.%2$I = lp.id AND strpos(l.name, o.name) > 0', r.t, r.pc);
    END IF;
  END LOOP;

  -- Chatter, activities, mails --------------------------------------------
  PERFORM pg_temp.anon('mail_message', 'body', '''<p>(anonymized)</p>''', 'body IS NOT NULL');
  PERFORM pg_temp.nulls('mail_message', ARRAY['subject', 'email_from', 'reply_to', 'record_name', 'preview']);
  PERFORM pg_temp.nulls('mail_tracking_value', ARRAY['old_value_char', 'new_value_char', 'old_value_text', 'new_value_text']);
  PERFORM pg_temp.nulls('mail_activity', ARRAY['note', 'summary', 'res_name']);
  PERFORM pg_temp.nulls('mail_notification', ARRAY['mail_email_address', 'failure_reason', 'sms_number']);
  PERFORM pg_temp.anon('mail_guest', 'name', '''Guest '' || id');
  PERFORM pg_temp.nulls('mail_guest', ARRAY['email']);
  PERFORM pg_temp.anon('discuss_channel', 'name', '''Chat '' || id', 'channel_type IN (''chat'', ''group'')');
  PERFORM pg_temp.wipe('bus_bus');
  PERFORM pg_temp.wipe('mail_mail');
  PERFORM pg_temp.wipe('mail_blacklist');
  PERFORM pg_temp.wipe('phone_blacklist');
  PERFORM pg_temp.wipe('sms_sms');
  PERFORM pg_temp.wipe('fetchmail_server');

  -- Attachments stored in the database (their files: FILESTORE_SQL) ----------
  IF pg_temp.has_tab('ir_attachment') THEN
    -- The same files as FILESTORE_SQL deletes: what people added (PDFs, mail
    -- attachments, CVs…), pictures of people, signatures. Content images
    -- (products, events, website…), public files and module data are kept.
    UPDATE ir_attachment a SET db_datas = NULL, index_content = NULL, description = NULL,
                             name = 'file' || id || coalesce(substring(name FROM '\.[A-Za-z0-9]{1,5}$'), '')
      WHERE a.res_model IS NOT NULL
        AND a.res_model NOT IN ('ir.ui.view', 'ir.ui.menu', 'ir.module.module', 'ir.asset', 'ir.attachment',
          'res.company', 'res.lang', 'website', 'website.page', 'theme.ir.attachment', 'web_editor.assets',
          'product.template', 'product.product', 'product.image', 'product.public.category')
        AND NOT coalesce(a.public, false)
        AND NOT (a.res_field IS NOT NULL AND a.res_field NOT ILIKE '%signature%'
                 AND a.res_model NOT IN ('res.partner', 'res.users', 'hr.employee', 'hr.employee.public',
                                         'hr.applicant', 'hr.candidate', 'hr.version', 'mail.guest'))
        AND NOT (a.res_model = 'res.partner' AND a.res_id IN (SELECT id FROM csb_keep))
        AND NOT EXISTS (SELECT 1 FROM ir_model_data d WHERE d.model = 'ir.attachment' AND d.res_id = a.id
                        AND d.module NOT LIKE '\_\_%')
        AND NOT EXISTS (SELECT 1 FROM ir_model_data d WHERE d.model = a.res_model AND d.res_id = a.res_id
                        AND d.module NOT LIKE '\_\_%');
  END IF;

  -- Wizards (transient records) and the live notification bus: emptied, they
  -- only hold leftovers of what people typed. A table still referenced elsewhere
  -- is left alone (the final check looks at it anyway).
  FOR r IN SELECT replace(model, '.', '_') AS t FROM ir_model WHERE transient LOOP
    BEGIN
      PERFORM pg_temp.wipe(r.t);
    EXCEPTION WHEN foreign_key_violation THEN NULL;
    END;
  END LOOP;

  -- HR ----------------------------------------------------------------------
  IF pg_temp.has_tab('hr_employee') THEN
    PERFORM pg_temp.anon('hr_employee', 'name', '''Employee '' || id');
    PERFORM pg_temp.anon('resource_resource', 'name', '''Employee '' || id', 'id IN (SELECT resource_id FROM hr_employee)');
    PERFORM pg_temp.anon('hr_employee', 'work_email', '''employee'' || id || ''@example.com''', 'work_email IS NOT NULL');
    PERFORM pg_temp.nulls('hr_employee', ARRAY['work_phone', 'mobile_phone', 'private_email', 'private_phone',
      'private_street', 'private_street2', 'private_city', 'private_zip', 'private_state_id', 'ssnid', 'sinid',
      'identification_id', 'passport_id', 'permit_no', 'visa_no', 'birthday', 'place_of_birth', 'country_of_birth',
      'emergency_contact', 'emergency_phone', 'spouse_complete_name', 'spouse_birthdate', 'notes', 'barcode', 'pin',
      'bank_account_id', 'private_car_plate', 'study_field', 'study_school', 'km_home_work', 'id_card_name',
      'driving_license_name', 'visa_expire', 'work_permit_expiration_date']);
    PERFORM pg_temp.anon('hr_employee', 'legal_name', '''Employee '' || id', 'legal_name IS NOT NULL');
    -- From 19.3, the private data lives on the employee's versions.
    PERFORM pg_temp.nulls('hr_version', ARRAY['identification_id', 'ssnid', 'sinid', 'passport_id',
      'passport_expiration_date', 'private_street', 'private_street2', 'private_city', 'private_zip',
      'private_state_id', 'private_car_plate', 'spouse_complete_name', 'spouse_birthdate', 'additional_note',
      'km_home_work', 'distance_home_work', 'birthday', 'place_of_birth', 'country_of_birth']);
  END IF;
  FOR r IN SELECT unnest(ARRAY['hr_applicant', 'hr_candidate']) AS t LOOP
    PERFORM pg_temp.anon(r.t, 'partner_name', '''Applicant '' || id', 'partner_name IS NOT NULL');
    PERFORM pg_temp.anon(r.t, 'email_from', '''applicant'' || id || ''@example.com''', 'email_from IS NOT NULL');
    PERFORM pg_temp.nulls(r.t, ARRAY['partner_phone', 'linkedin_profile', 'description', 'email_normalized',
      'partner_phone_sanitized', 'phone_sanitized', 'applicant_notes', 'email_cc']);
  END LOOP;

  -- Helpdesk, calendar, events, marketing, payments, website ----------------
  PERFORM pg_temp.nulls('helpdesk_ticket', ARRAY['partner_name', 'partner_email', 'partner_phone', 'description', 'email_cc',
    'partner_company_name']);
  PERFORM pg_temp.anon('calendar_event', 'name', '''Event '' || id');
  PERFORM pg_temp.nulls('calendar_event', ARRAY['description', 'location', 'videocall_location']);
  PERFORM pg_temp.nulls('calendar_attendee', ARRAY['common_name']);
  PERFORM pg_temp.anon('event_registration', 'name', '''Attendee '' || id', 'name IS NOT NULL');
  PERFORM pg_temp.anon('event_registration', 'email', '''attendee'' || id || ''@example.com''', 'email IS NOT NULL');
  PERFORM pg_temp.nulls('event_registration', ARRAY['phone', 'company_name']);
  PERFORM pg_temp.anon('mailing_contact', 'name', '''Contact M'' || id', 'name IS NOT NULL');
  PERFORM pg_temp.anon('mailing_contact', 'email', '''mailing'' || id || ''@example.com''', 'email IS NOT NULL');
  PERFORM pg_temp.nulls('mailing_contact', ARRAY['company_name', 'email_normalized']);
  PERFORM pg_temp.nulls('mailing_trace', ARRAY['email', 'trace_email']);
  PERFORM pg_temp.nulls('payment_transaction', ARRAY['partner_name', 'partner_email', 'partner_phone', 'partner_address',
    'partner_zip', 'partner_city', 'provider_reference']);
  PERFORM pg_temp.nulls('payment_token', ARRAY['payment_details', 'provider_ref']);
  PERFORM pg_temp.wipe('website_track');
  PERFORM pg_temp.nulls('website_visitor', ARRAY['email', 'mobile', 'name', 'access_token']);
  PERFORM pg_temp.nulls('pos_order', ARRAY['email', 'mobile', 'access_token']);

  -- Safety net: every nullable text column named like a secret, everywhere.
  FOR r IN
    SELECT table_name AS t, column_name AS c FROM information_schema.columns
    WHERE table_schema = 'public' AND is_nullable = 'YES'
      AND data_type IN ('character varying', 'text')
      AND column_name ~* '(password|passwd|secret|token|api_?key)'
      AND table_name IN (SELECT table_name FROM information_schema.tables
                         WHERE table_schema = 'public' AND table_type = 'BASE TABLE')
  LOOP
    EXECUTE format('UPDATE %I SET %I = NULL WHERE %I IS NOT NULL', r.t, r.c, r.c);
  END LOOP;
  DELETE FROM ir_config_parameter
    WHERE key ~* '(api_?key|token|secret|password|passwd)'
      AND key NOT IN ('database.secret', 'database.uuid', 'database.create_date');
END $$;

-- Any column: a whole value that is still a real one gets the anonymized
-- value (contact names and emails: the new ones; other names and emails: a
-- placeholder; addresses, phones, IBANs, IDs: emptied). The technical ir_*
-- tables (modules, views, menus…) are left out, but attachments and settings.
UPDATE csb_terms t SET new = CASE
    WHEN t.kind = 'name' THEN coalesce((SELECT name FROM res_partner WHERE id = t.pid), 'Anonymized')
    WHEN t.kind = 'email' THEN coalesce((SELECT email FROM res_partner WHERE id = t.pid), 'anonymized@example.com')
  END;
CREATE TEMP TABLE csb_cols AS
  SELECT c.table_name AS t, c.column_name AS c, c.data_type AS typ FROM information_schema.columns c
    JOIN information_schema.tables tb ON tb.table_schema = c.table_schema AND tb.table_name = c.table_name
   WHERE c.table_schema = 'public' AND tb.table_type = 'BASE TABLE'
     AND c.data_type IN ('character varying', 'text', 'jsonb')
     AND (c.table_name !~ '^ir_' OR c.table_name IN ('ir_attachment', 'ir_config_parameter', 'ir_mail_server'))
     AND c.table_name NOT IN ('res_country', 'res_country_state', 'res_currency', 'res_lang', 'res_bank', 'res_groups');
DO $$
DECLARE r record; n bigint;
BEGIN
  FOR r IN SELECT * FROM csb_cols WHERE typ <> 'jsonb' ORDER BY 1, 2 LOOP
    EXECUTE format('SELECT count(*) FROM %I x WHERE lower(trim(x.%I)) IN (SELECT term FROM csb_terms)', r.t, r.c) INTO n;
    CONTINUE WHEN n = 0;
    BEGIN
      EXECUTE format('UPDATE %1$I x SET %2$I = t.new FROM csb_terms t WHERE lower(trim(x.%2$I)) = t.term', r.t, r.c);
    EXCEPTION WHEN OTHERS THEN -- required, unique, too long…: random text instead
      BEGIN
        EXECUTE format('UPDATE %1$I x SET %2$I = left(md5(random()::text || clock_timestamp()::text), 12)
                        WHERE lower(trim(x.%2$I)) IN (SELECT term FROM csb_terms)', r.t, r.c);
      EXCEPTION WHEN OTHERS THEN NULL; -- left as is: the check below refuses the copy
      END;
    END;
  END LOOP;
END $$;

-- Contacts anonymized (shown by odoodb).
SELECT count(*) FROM res_partner WHERE id NOT IN (SELECT id FROM csb_keep);

-- Check: nothing personal left. Prints "<leaks><TAB><mentions>": leaks is 0,
-- or the columns still holding a real value (the caller then refuses the
-- copy); mentions lists the free-text columns where a sample of the real
-- names, emails… still shows up inside the text (a warning: a task called
-- "Call John Smith", a template signed by the admin).
CREATE TEMP TABLE csb_leaks (place text, n bigint);
CREATE TEMP TABLE csb_mentions (place text, n bigint);
INSERT INTO csb_leaks
  SELECT 'res_partner (not renamed)', count(*) FROM res_partner
   WHERE id NOT IN (SELECT id FROM csb_keep)
     AND (email IS NOT NULL AND email NOT LIKE '%@example.com' OR name !~ '^(Contact|Company) [0-9]+$')
  HAVING count(*) > 0;
DO $$
DECLARE r record; b record; n bigint;
BEGIN
  CREATE TEMP TABLE csb_re AS
    SELECT string_agg(regexp_replace(term, '([^[:alnum:][:space:]])', '\\\1', 'g'), '|') AS re
    FROM (SELECT term, (row_number() OVER ()) / 100 AS g FROM csb_terms WHERE sample) s
    GROUP BY g;
  FOR r IN SELECT * FROM csb_cols ORDER BY 1, 2 LOOP
    IF r.typ <> 'jsonb' THEN
      EXECUTE format('SELECT count(*) FROM %I x WHERE lower(trim(x.%I)) IN (SELECT term FROM csb_terms)', r.t, r.c) INTO n;
      IF n > 0 THEN INSERT INTO csb_leaks VALUES (r.t || '.' || r.c, n); CONTINUE; END IF;
    END IF;
    FOR b IN SELECT re FROM csb_re LOOP
      EXECUTE format('SELECT count(*) FROM (SELECT 1 FROM %I WHERE %I::text ~* %L LIMIT 1000) s', r.t, r.c, b.re) INTO n;
      IF n > 0 THEN INSERT INTO csb_mentions VALUES (r.t || '.' || r.c, n); EXIT; END IF;
    END LOOP;
  END LOOP;
END $$;
SELECT coalesce((SELECT string_agg(place || ' (' || n || ')', ', ' ORDER BY place) FROM csb_leaks), '0')
       || E'\t' || coalesce((SELECT string_agg(place || ' (' || n || ')', ', ' ORDER BY place) FROM csb_mentions), '');
"""


# Version of the anonymization, kept in the database (odoodb.anonymize_version) with the date and the
# last contact id it covered: claude-sandbox (ANON_VERSION) opens a database to Claude only when it
# carries the current version. Bump both when ANONYMIZE_SQL cleans more.
ANONYMIZE_VERSION = "2"

# The files people added (invoice PDFs, contracts, mail attachments, CVs, documents), the pictures of people and
# handwritten signatures are deleted from the filestore; everything a module installed (installed or not), public files,
# the website's images and the pictures of every other record are kept. The same SQL as claude-sandbox (FILESTORE_SQL):
# prints the files to delete.
FILESTORE_SQL = r"""SET client_min_messages = warning;
CREATE TEMP TABLE csb_kept_models (m text);
INSERT INTO csb_kept_models VALUES ('ir.ui.view'), ('ir.ui.menu'), ('ir.module.module'), ('ir.asset'),
  ('ir.attachment'), ('res.company'), ('res.lang'), ('website'), ('website.page'), ('theme.ir.attachment'),
  ('web_editor.assets'), ('product.template'), ('product.product'), ('product.image'), ('product.public.category');
CREATE TEMP TABLE csb_person_models (m text);
INSERT INTO csb_person_models VALUES ('res.partner'), ('res.users'), ('hr.employee'), ('hr.employee.public'),
  ('hr.applicant'), ('hr.candidate'), ('hr.version'), ('mail.guest');
-- Partners that aren't people: your companies, OdooBot, AI agents, chatbots.
CREATE TEMP TABLE csb_keep_partners AS
  SELECT partner_id AS id FROM res_company WHERE partner_id IS NOT NULL
  UNION SELECT partner_id FROM res_users WHERE id = 1 AND partner_id IS NOT NULL;
DO $$ BEGIN
  IF EXISTS (SELECT 1 FROM information_schema.columns
             WHERE table_schema = 'public' AND table_name = 'ai_agent' AND column_name = 'partner_id') THEN
    EXECUTE 'INSERT INTO csb_keep_partners SELECT partner_id FROM ai_agent WHERE partner_id IS NOT NULL';
  END IF;
  IF EXISTS (SELECT 1 FROM information_schema.columns
             WHERE table_schema = 'public' AND table_name = 'chatbot_script' AND column_name = 'operator_partner_id') THEN
    EXECUTE 'INSERT INTO csb_keep_partners SELECT operator_partner_id FROM chatbot_script WHERE operator_partner_id IS NOT NULL';
  END IF;
END $$;
CREATE TEMP TABLE csb_kept_att AS
  SELECT a.id, a.store_fname FROM ir_attachment a
   WHERE a.store_fname IS NOT NULL
     AND (a.res_model IS NULL OR a.res_model IN (SELECT m FROM csb_kept_models) OR a.public
          OR (a.res_field IS NOT NULL AND a.res_field NOT ILIKE '%signature%'
              AND a.res_model NOT IN (SELECT m FROM csb_person_models))
          OR (a.res_model = 'res.partner' AND a.res_id IN (SELECT id FROM csb_keep_partners))
          OR EXISTS (SELECT 1 FROM ir_model_data d WHERE d.model = 'ir.attachment' AND d.res_id = a.id
                     AND d.module NOT LIKE '\_\_%')
          OR EXISTS (SELECT 1 FROM ir_model_data d WHERE d.model = a.res_model AND d.res_id = a.res_id
                     AND d.module NOT LIKE '\_\_%'));
CREATE TEMP TABLE csb_files AS
  SELECT store_fname FROM ir_attachment
   WHERE store_fname IS NOT NULL AND id NOT IN (SELECT id FROM csb_kept_att)
  EXCEPT
  SELECT store_fname FROM csb_kept_att;
UPDATE ir_attachment SET store_fname = NULL, file_size = 0 WHERE store_fname IN (SELECT store_fname FROM csb_files);
SELECT store_fname FROM csb_files;
"""


def _psql_file(db_name: str, sql: str) -> tuple[int, str, str]:
    """Runs a multi-statement SQL script in one transaction (psql -1 -f)."""
    import tempfile
    with tempfile.NamedTemporaryFile("w", suffix=".sql", prefix="odoodb-", delete=False, encoding="utf-8") as fh:
        fh.write(sql)
    try:
        return run_cmd([_find_psql(), "-d", db_name, "-v", "ON_ERROR_STOP=1", "-X", "-q", "-1", "-tA",
                        "-f", fh.name], timeout=3600)
    finally:
        Path(fh.name).unlink(missing_ok=True)


def drop_failed_copy(db_name: str, with_script: bool = False) -> None:
    """Supprime une base qui vient d'être créée (restore/duplicate) mais n'a pas pu être anonymisée :
    base et filestore (+ le script copié par un duplicate), pour ne jamais laisser une copie avec des
    données personnelles."""
    import shutil
    if with_script:
        delete_db_complete(db_name)
    else:
        _terminate_db_connections(db_name)
        run_cmd([_find_dropdb(), "--if-exists", db_name])
    shutil.rmtree(get_default_filestore_dir(db_name), ignore_errors=True)


def anonymize_database(db_name: str, keep_files: bool = False) -> tuple[bool, list[str]]:
    """Anonymise une base (contacts, utilisateurs, chatter…) en une transaction, puis contrôle toutes
    les colonnes texte de toutes les tables. False si le SQL échoue ou si une vraie valeur reste
    quelque part : la base ne doit alors pas être utilisée telle quelle. Les noms encore cités dans
    du texte libre (une tâche « Appeler Jean Dupont ») donnent un avertissement, pas un échec."""
    import tempfile
    psql = _find_psql()
    with tempfile.NamedTemporaryFile("w", suffix=".sql", prefix="odoodb-anonymize-", delete=False,
                                     encoding="utf-8") as fh:
        fh.write(ANONYMIZE_SQL)
    try:
        code, out, err = run_cmd([psql, "-d", db_name, "-v", "ON_ERROR_STOP=1", "-X", "-q", "-1", "-tA",
                                  "-f", fh.name], timeout=3600)
    finally:
        Path(fh.name).unlink(missing_ok=True)
    rows = [line.strip() for line in out.splitlines() if line.strip()]
    if code != 0 or len(rows) < 2 or not rows[-2].isdigit():
        detail = (err or out).strip().splitlines()
        error = next((line.split("ERROR:", 1)[1].strip() for line in detail if "ERROR:" in line),
                     detail[-1] if detail else "no output")
        return False, [f"✗ Anonymization failed: {error}"]
    done = int(rows[-2])
    leaks, _, mentions = rows[-1].partition("\t")
    if leaks.strip() != "0":
        return False, [f"✗ Anonymization check failed: real personal data left in {leaks.strip()}"]
    # Attachment files people added: deleted from the filestore (Odoo would serve them), unless kept
    # on purpose (--keep-filestore).
    import re
    removed = 0
    code, out, _ = (1, "", "") if keep_files else _psql_file(db_name, FILESTORE_SQL)
    if code == 0:
        store = get_default_filestore_dir(db_name)
        for fname in out.split():
            if re.fullmatch(r"[0-9a-f]{2}/[0-9a-f]{40}", fname) and (store / fname).is_file():
                (store / fname).unlink()
                removed += 1
    code, out, _ = run_cmd([psql, "-X", "-tAc", "SELECT coalesce(max(id), 0) FROM res_partner", "-d", db_name])
    mark_database(db_name, anonymized=_now_iso(), anonymize_version=ANONYMIZE_VERSION,
                  anonymize_files="kept" if keep_files else "deleted",
                  anonymize_partner_max=out.strip() if code == 0 and out.strip().isdigit() else "0")
    lines = [f"✓ {done} contacts anonymized"]
    if keep_files:
        lines.append("⚠ Attachment files kept on purpose: they hold real data (PDFs, contracts, mail attachments)")
    elif removed:
        lines.append(f"✓ {removed} attachment files removed")
    if mentions.strip():
        lines.append(f"⚠ Real names or emails still mentioned inside free text: {mentions.strip()}")
    return True, lines


# Where a database comes from, kept in the database itself (ir_config_parameter) so that it follows
# renames and copies: odoodb.dump (file restored), odoodb.dump_date, odoodb.anonymized, odoodb.sanitized.
MARK_PREFIX = "odoodb."


def _now_iso() -> str:
    from datetime import datetime
    return datetime.now().strftime("%Y-%m-%dT%H:%M:%S")


def mark_database(db_name: str, **values: str) -> bool:
    """Stores odoodb.<key> = value in ir_config_parameter (best effort)."""
    rows = ", ".join(
        "('{}', '{}', 1, 1, now() at time zone 'utc', now() at time zone 'utc')".format(
            (MARK_PREFIX + k).replace("'", "''"), str(v).replace("'", "''"))
        for k, v in values.items())
    if not rows:
        return True
    sql = ("INSERT INTO ir_config_parameter (key, value, create_uid, write_uid, create_date, write_date) "
           f"VALUES {rows} ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, write_date = EXCLUDED.write_date;")
    code, _, _ = run_cmd([_find_psql(), "-X", "-q", "-d", db_name, "-c", sql])
    return code == 0

def sanitize_database(db_name: str) -> list[str]:
    """Nettoie une base importée depuis un dump SaaS/Odoo.sh (admin/admin, crons off, etc.)."""
    psql = _find_psql()
    log_lines = []
    for label, sql in SANITIZE_STATEMENTS:
        code, _, err = run_cmd([psql, "-d", db_name, "-c", sql])
        if code == 0:
            log_lines.append(f"✓ {label}")
        else:
            log_lines.append(f"✗ {label}: {err.strip() or 'failed'}")
    mark_database(db_name, sanitized=_now_iso())
    return log_lines


def create_db_from_dump(
    db_name: str,
    dump_path: str,
    filestore_path: Optional[str] = None,
    drop_existing: bool = False,
    sanitize: bool = True,
    anonymize: bool = False,
    keep_files: bool = False,
) -> tuple[bool, str, list[str]]:
    """Crée une base à partir d'un dump.sql (+ filestore optionnel) et la sanitize (et l'anonymise)."""
    import shutil

    log_lines = []
    dump_file = Path(dump_path).expanduser()
    if not dump_file.is_file():
        return False, f"Dump file not found: {dump_path}", log_lines

    if db_exists(db_name):
        if not drop_existing:
            return False, f"Database {db_name} already exists.", log_lines
        ok_del, msg_del = delete_db_complete(db_name)
        log_lines.append(msg_del if ok_del else f"✗ Deletion: {msg_del}")
        if not ok_del:
            return False, msg_del, log_lines

    createdb = _find_createdb()
    code, out, err = run_cmd([createdb, db_name])
    if code != 0:
        return False, f"createdb: {err or out}", log_lines
    log_lines.append(f"✓ Database {db_name} created")

    psql = _find_psql()
    code, out, err = run_cmd([psql, "-d", db_name, "-f", str(dump_file)], timeout=3600)
    if code != 0:
        return False, f"Dump import failed: {err or out}", log_lines
    log_lines.append("✓ Dump imported")

    if filestore_path:
        src = Path(filestore_path).expanduser()
        if not src.is_dir():
            log_lines.append(f"✗ Filestore folder not found: {filestore_path}")
        else:
            dest = get_default_filestore_dir(db_name)
            try:
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copytree(src, dest, dirs_exist_ok=True)
                log_lines.append(f"✓ Filestore copied to {dest}")
            except OSError as e:
                log_lines.append(f"✗ Filestore copy failed: {e}")

    if anonymize:
        ok_anon, lines = anonymize_database(db_name, keep_files=keep_files)
        log_lines.extend(lines)
        if not ok_anon:
            drop_failed_copy(db_name)
            return False, f"{db_name} could not be anonymized: it was deleted.", log_lines
    if sanitize or anonymize:
        log_lines.extend(sanitize_database(db_name))

    return True, f"{db_name} imported from dump", log_lines


def stop_all_odoo_servers() -> tuple[int, str]:
    """Arrête tous les processus Odoo. Retourne (nb_arrêtés, message)."""
    pids: list[int] = []
    try:
        import psutil
        for proc in psutil.process_iter(["pid", "cmdline"]):
            try:
                cmdline = proc.info.get("cmdline") or []
                cmdstr = " ".join(cmdline) if isinstance(cmdline, list) else str(cmdline)
                if "odoo-bin" in cmdstr or "odoo.py" in cmdstr:
                    pids.append(proc.info["pid"])
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass
    except (ImportError, PermissionError):
        code, out, _ = run_cmd(["/usr/bin/ps", "-A", "-o", "pid,command"])
        if code != 0:
            return 0, "Could not list processes"
        for line in out.split("\n"):
            if "odoo-bin" in line or "odoo.py" in line:
                pid_m = re.match(r"^\s*(\d+)", line)
                if pid_m:
                    pids.append(int(pid_m.group(1)))
    if not pids:
        return 0, "No running Odoo process"
    import signal
    for pid in pids:
        try:
            os.kill(pid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError):
            pass
    return len(pids), f"{len(pids)} Odoo process(es) stopped"


def start_odoo_server(
    odoo_path: str,
    db_name: str,
    addons_path: str,
    pyenv_env: Optional[str],
) -> tuple[bool, str]:
    """
    Démarre Odoo en mode serveur (en arrière-plan) pour la base donnée.
    Retourne (ok, message). Le serveur écoute sur 8069.
    """
    core_path = _community_path(odoo_path)
    odoo_bin = core_path / "odoo-bin"
    if not odoo_bin.exists():
        return False, f"odoo-bin not found: {odoo_bin}"

    from config import get_odoo_http_port
    port = get_odoo_http_port()
    base_cmd = [
        "python3", str(odoo_bin),
        "--addons-path", addons_path,
        "--limit-memory-hard", "0",
        "--db-filter", f"^{db_name}$",
        "-d", db_name,
        "--without-demo=all",
        "--http-port", str(port),
    ]

    env = _env_with_path()
    env.pop("PYTHONHOME", None)
    env.pop("PYTHONPATH", None)
    if pyenv_env:
        from config import get_pyenv_root
        pyenv_root = get_pyenv_root() or os.environ.get("PYENV_ROOT", os.path.expanduser("~/.pyenv"))
        venv_python = Path(pyenv_root) / "versions" / pyenv_env / "bin" / "python3"
        if venv_python.exists():
            base_cmd[0] = str(venv_python)

    try:
        subprocess.Popen(
            base_cmd,
            cwd=str(core_path),
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        return True, f"Odoo started for {db_name} → http://localhost:{port}"
    except Exception as e:
        return False, str(e)


def create_launch_script(
    odoo_path: str,
    db_name: str,
    addons_path: str,
    pyenv_env: Optional[str],
    version: str = "19",
    branch: str = "19.0",
    scripts_dir: Optional[str] = None,
    scripts_subdir: Optional[str] = None,
    install_modules: Optional[list[str]] = None,
    update_modules: Optional[list[str]] = None,
    update_mode: str = "reinit",
    port: Optional[int] = None,
) -> tuple[bool, str]:
    """
    Crée un script shell pour lancer Odoo sur cette base.
    port : port HTTP (défaut : celui de la base dans les réglages).
    scripts_subdir : sous-dossier direct sous scripts_dir (optionnel).
    VERSION= dans le script reprend le nom exact de la branche (ex. saas~19.2).
    Retourne (ok, chemin_du_script ou message d'erreur).
    """
    import os as _os
    import shlex

    from config import get_db_port, get_pyenv_for_branch

    _odoo = Path(odoo_path).expanduser().resolve()
    if scripts_dir:
        base_path = Path(_os.path.expanduser(scripts_dir))
    else:
        base_path = _odoo / "Scripts"
    sub = _safe_scripts_subdir(scripts_subdir or "")
    scripts_path = base_path / sub if sub else base_path
    scripts_path.mkdir(parents=True, exist_ok=True)

    core_path = _community_path(odoo_path)
    odoo_bin = core_path / "odoo-bin"
    if not odoo_bin.exists():
        return False, f"odoo-bin not found: {odoo_bin}"

    script_name = f"odoo-{db_name}.sh"
    script_path = scripts_path / script_name
    core_str = str(core_path)
    odoo_bin_str = str(odoo_bin)

    install_mods = ",".join([m.strip() for m in (install_modules or []) if (m or "").strip()])
    update_mods = ",".join([m.strip() for m in (update_modules or []) if (m or "").strip()])
    if update_mode not in {"reinit", "update"}:
        update_mode = "reinit"

    script_version = (branch or version or "19.0").strip()
    branch_name = (branch or script_version).strip()
    pyenv_default = (pyenv_env or "").strip() or get_pyenv_for_branch(branch_name)
    version_assign = f"VERSION={shlex.quote(script_version)}"
    branch_assign = f"BRANCH={shlex.quote(branch_name)}"
    pyenv_default_q = shlex.quote(pyenv_default)

    content = f"""#!/bin/bash
set -euo pipefail
unset PYENV_VERSION VIRTUAL_ENV

DB={db_name}
{version_assign}
{branch_assign}
ADDONS="{addons_path}"
INSTALL_MODULES="{install_mods}"
UPDATE_MODULES="{update_mods}"
UPDATE_MODE="{update_mode}"

cd {core_str}

PYENV_ENV="${{PYENV_ENV:-{pyenv_default_q}}}"
export PYENV_VERSION="${{PYENV_ENV}}"
PYENV_ROOT="${{PYENV_ROOT:-$HOME/.pyenv}}"
PYTHON="${{PYTHON:-${{PYENV_ROOT}}/versions/${{PYENV_ENV}}/bin/python3}}"
[[ -x "$PYTHON" ]] || PYTHON="python3"
PSQL_BIN="${{PSQL_BIN:-psql}}"

ARGS=(
  --addons-path "$ADDONS"
  --limit-memory-hard 0
  --db-filter "^${{DB}}$"
  -d "$DB"
  --dev=all
  --http-port={port or get_db_port(db_name)}
  --http-interface=127.0.0.1
)

DB_EXISTS=0
if "$PSQL_BIN" -lqt 2>/dev/null | cut -d '|' -f 1 | sed 's/[[:space:]]//g' | grep -Fxq "$DB"; then
  DB_EXISTS=1
fi

if [[ "$DB_EXISTS" -eq 1 ]]; then
  if [[ "$UPDATE_MODE" == "update" ]]; then
    if [[ -n "$UPDATE_MODULES" ]]; then
      ARGS+=(-u "$UPDATE_MODULES")
    fi
  else
    if [[ -n "$UPDATE_MODULES" ]]; then
      ARGS+=(--reinit "$UPDATE_MODULES")
    fi
  fi
else
  if [[ -n "$INSTALL_MODULES" ]]; then
    ARGS+=(-i "$INSTALL_MODULES")
  fi
fi

exec "$PYTHON" {odoo_bin_str} \\
  "${{ARGS[@]}}"
"""
    try:
        script_path.write_text(content, encoding="utf-8")
        script_path.chmod(0o755)
        return True, str(script_path)
    except PermissionError as e:
        return False, f"Permission denied for {script_path}: {e}"
    except OSError as e:
        return False, f"Could not write to {script_path}: {e}"
    except Exception as e:
        return False, str(e)


def build_addons_path(odoo_path: str, extra_folders: list[str]) -> str:
    """Construit le --addons-path à partir du chemin Odoo et dossiers custom."""
    community_addons = _community_path(odoo_path) / "addons"
    if not community_addons.is_dir():
        # Chemin reçu sans addons/ : on retombe sur le dossier community des réglages.
        configured = _community_path() / "addons"
        if configured.is_dir():
            community_addons = configured
    parts = [str(community_addons)]
    enterprise = _effective_enterprise_path()
    if enterprise:
        parts.append(str(enterprise))
    for f in extra_folders:
        p = Path(f).resolve()
        if p.is_dir() and str(p) not in parts:
            parts.append(str(p))
    return ",".join(parts)


def get_script_config(script_path: Path) -> dict:
    """Retourne la config launch du script (addons/modules/mode)."""
    text = script_path.read_text(encoding="utf-8")
    def _extract(name: str) -> str:
        m = re.search(rf"^{name}\s*=\s*\"([^\"]*)\"", text, re.MULTILINE)
        if m:
            return m.group(1).strip()
        m = re.search(rf"^{name}\s*=\s*([^\n#]+)", text, re.MULTILINE)
        return (m.group(1).strip().strip("'").strip('"') if m else "")
    addons_path = _extract("ADDONS")
    install_modules = _extract("INSTALL_MODULES")
    update_modules = _extract("UPDATE_MODULES")
    update_mode = _extract("UPDATE_MODE") or "reinit"
    if update_mode not in {"reinit", "update"}:
        update_mode = "reinit"
    return {
        "addons_path": addons_path,
        "install_modules": install_modules,
        "update_modules": update_modules,
        "update_mode": update_mode,
    }


def update_script_config(
    script_path: Path,
    addons_path: str,
    install_modules: list[str],
    update_modules: list[str],
    update_mode: str,
) -> tuple[bool, str]:
    """Met à jour la config de lancement d'un script existant."""
    try:
        text = script_path.read_text(encoding="utf-8")
    except Exception as e:
        return False, str(e)
    if update_mode not in {"reinit", "update"}:
        update_mode = "reinit"
    install_mods = ",".join([m.strip() for m in install_modules if (m or "").strip()])
    update_mods = ",".join([m.strip() for m in update_modules if (m or "").strip()])
    replacements = {
        "ADDONS": addons_path,
        "INSTALL_MODULES": install_mods,
        "UPDATE_MODULES": update_mods,
        "UPDATE_MODE": update_mode,
    }
    missing_vars: list[str] = []
    for var, val in replacements.items():
        if re.search(rf"^{var}\s*=", text, re.MULTILINE):
            text = re.sub(rf"^{var}\s*=.*$", f'{var}="{val}"', text, flags=re.MULTILINE)
        else:
            missing_vars.append(var)
    if missing_vars:
        if re.search(r"^ADDONS\s*=", text, re.MULTILINE):
            insert_block = "\n".join(f'{var}="{replacements[var]}"' for var in missing_vars if var != "ADDONS")
            text = re.sub(r"^(ADDONS\s*=.*)$", rf"\1\n{insert_block}", text, count=1, flags=re.MULTILINE)
        elif "ADDONS" in missing_vars:
            header_block = "\n".join(f'{var}="{replacements[var]}"' for var in replacements)
            text = header_block + "\n" + text
    try:
        script_path.write_text(text, encoding="utf-8")
        script_path.chmod(0o755)
        return True, str(script_path)
    except Exception as e:
        return False, str(e)


def get_script_http_port(script_path: Path) -> Optional[int]:
    """Lit le port --http-port actuellement écrit dans le script."""
    try:
        text = script_path.read_text(encoding="utf-8")
    except OSError:
        return None
    m = re.search(r"--http-port[=\s]+(\d+)", text)
    return int(m.group(1)) if m else None


def set_script_http_port(script_path: Path, port: int) -> tuple[bool, str]:
    """Remplace le --http-port dans le script (pour lancer plusieurs bases en simultané)."""
    try:
        text = script_path.read_text(encoding="utf-8")
    except OSError as e:
        return False, str(e)
    new_text, n = re.subn(r"(--http-port[=\s]+)\d+", rf"\g<1>{int(port)}", text)
    if n == 0:
        return False, "--http-port option not found in the script"
    try:
        script_path.write_text(new_text, encoding="utf-8")
        script_path.chmod(0o755)
    except OSError as e:
        return False, str(e)
    return True, f"Port {port} applied to the {script_path.stem} script"


def get_effective_db_port(db_name: str) -> int:
    """Port HTTP effectif pour une base : celui écrit dans son script si elle en a un, sinon l'override/port global."""
    from config import get_db_port

    script_path = get_script_path_for_db(db_name)
    if script_path:
        port = get_script_http_port(script_path)
        if port:
            return port
    return get_db_port(db_name)


def set_db_port(db_name: str, port: int) -> tuple[bool, str]:
    """Définit le port HTTP d'une base : patch son script s'il existe, et le garde en config sinon."""
    from config import save_db_port

    save_db_port(db_name, port)
    script_path = get_script_path_for_db(db_name)
    if script_path:
        return set_script_http_port(script_path, port)
    return True, f"Port {port} saved for {db_name}"


def _module_exists_in_addons_root(addons_root: Path, module_name: str) -> bool:
    """Vérifie si un module existe dans un dossier addons donné."""
    if not addons_root.is_dir():
        return False
    candidate = addons_root / module_name
    return candidate.is_dir() and (candidate / "__manifest__.py").exists()


def _detect_module_parent_dirs(odoo_path: str, modules: list[str]) -> list[str]:
    """
    Détecte les dossiers addons probables pour les modules demandés.
    Recherche dans les sous-dossiers de la racine Odoo (hors core/enterprise/scripts).
    """
    if not modules:
        return []
    odoo_root = _community_path(odoo_path).parent
    if not odoo_root.is_dir():
        return []
    ignored = {"scripts", ".git", "__pycache__"}
    skip_paths = {_community_path(odoo_path).resolve()}
    enterprise = _effective_enterprise_path()
    if enterprise:
        skip_paths.add(enterprise.resolve())
    found: list[str] = []
    seen: set[str] = set()
    for child in odoo_root.iterdir():
        if (not child.is_dir() or child.name in ignored or child.name.startswith(".")
                or child.resolve() in skip_paths):
            continue
        for module_name in modules:
            if not module_name or module_name in seen:
                continue
            if _module_exists_in_addons_root(child, module_name):
                found.append(str(child.resolve()))
                seen.add(module_name)
        if len(seen) == len(modules):
            break
    return list(dict.fromkeys(found))


def build_addons_path_for_modules(
    odoo_path: str,
    extra_folders: list[str],
    modules: list[str],
) -> tuple[str, list[str], list[str]]:
    """
    Construit le addons-path final avec auto-détection des dossiers nécessaires.
    Retourne (addons_path, dossiers_detectes, modules_introuvables).
    """
    modules_clean = [m.strip() for m in modules if (m or "").strip()]
    base_parts = [p for p in build_addons_path(odoo_path, extra_folders).split(",") if p]
    found_dirs = _detect_module_parent_dirs(odoo_path, modules_clean)
    for path in found_dirs:
        if path not in base_parts:
            base_parts.append(path)
    missing: list[str] = []
    for module_name in modules_clean:
        exists = any(_module_exists_in_addons_root(Path(addons_root), module_name) for addons_root in base_parts)
        if not exists:
            missing.append(module_name)
    return ",".join(base_parts), found_dirs, missing


def get_modules_in_folder(folder: str) -> list[str]:
    """Récupère les noms des modules (dossiers avec __manifest__.py) dans un répertoire."""
    mods = []
    path = Path(folder)
    if not path.is_dir():
        return mods
    for item in path.iterdir():
        if item.is_dir() and (item / "__manifest__.py").exists():
            mods.append(item.name)
    return sorted(mods)


def run_odoo(
    odoo_path: str,
    db_name: str,
    addons_path: str,
    install_modules: list[str],
    update_modules: list[str],
    pyenv_env: Optional[str],
    on_output: callable = None,
) -> tuple[int, str]:
    """
    Lance odoo-bin pour créer ou mettre à jour la base.
    - install_modules: utilisés si la DB n'existe pas (-i)
    - update_modules: utilisés si la DB existe (--reinit)
    - on_output: callback(msg) pour afficher la sortie en temps réel
    """
    from config import get_db_port
    core_path = _community_path(odoo_path)
    odoo_bin = core_path / "odoo-bin"
    if not odoo_bin.exists():
        return -1, f"odoo-bin not found: {odoo_bin}"

    base_cmd = [
        "python3", str(odoo_bin),
        "--addons-path", addons_path,
        "--limit-memory-hard", "0",
        "--db-filter", f"^{db_name}$",
        "-d", db_name,
        "--without-demo=all",
        "--dev=xml",
        "--http-port", str(get_db_port(db_name)),
    ]

    if db_exists(db_name):
        # DB existe: reinit avec les modules de mise à jour
        if update_modules:
            base_cmd += ["--reinit", ",".join(update_modules)]
        else:
            base_cmd += ["--reinit"]
    else:
        # Création: installation des modules
        if install_modules:
            base_cmd += ["-i", ",".join(install_modules)]

    env = _env_with_path()
    # Éviter que PYTHONHOME/PYTHONPATH de l'app (ex. py2app) ne pollue le sous-processus
    env.pop("PYTHONHOME", None)
    env.pop("PYTHONPATH", None)
    if pyenv_env:
        from config import get_pyenv_root
        pyenv_root = get_pyenv_root() or os.environ.get("PYENV_ROOT", os.path.expanduser("~/.pyenv"))
        venv_python = Path(pyenv_root) / "versions" / pyenv_env / "bin" / "python3"
        if venv_python.exists():
            base_cmd[0] = str(venv_python)

    def _output(line: str):
        if on_output and line.strip():
            on_output(line)

    try:
        proc = subprocess.Popen(
            base_cmd,
            cwd=str(core_path),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace",
            bufsize=1,
        )
        full_out = []
        for line in proc.stdout:
            full_out.append(line)
            _output(line.rstrip())
        proc.wait()
        return proc.returncode or 0, "".join(full_out)
    except Exception as e:
        return -1, str(e)


def list_installed_modules(db_name: str) -> list[str]:
    """Liste les modules à l'état 'installed' d'une base."""
    if not db_exists(db_name):
        return []
    psql = _find_psql()
    code, out, _ = run_cmd([
        psql, "-d", db_name, "-t", "-A",
        "-c", "SELECT name FROM ir_module_module WHERE state='installed' ORDER BY name;",
    ])
    if code != 0:
        return []
    return [line.strip() for line in out.splitlines() if line.strip()]


def export_module_po(
    db_name: str,
    module_name: str,
    lang: str,
    odoo_path: Optional[str] = None,
    version: Optional[str] = None,
    on_output: Optional[callable] = None,
) -> tuple[bool, str]:
    """Exporte le fichier .po d'un module pour une langue via odoo-bin.

    La syntaxe CLI diffère selon la version :
    - 18 (et antérieures) : flags globaux --i18n-export/--language/--modules.
    - 19 (et suivantes)   : sous-commande `odoo-bin i18n export`.

    Retourne (True, chemin_du_po) ou (False, message_erreur).
    """
    core_path = _community_path(odoo_path)
    odoo_bin = core_path / "odoo-bin"
    if not odoo_bin.exists():
        return False, f"odoo-bin not found: {odoo_bin}"

    from config import get_odoo_enterprise_path, get_pyenv_for_branch, get_pyenv_root
    enterprise = get_odoo_enterprise_path()
    addons_path, _, missing = build_addons_path_for_modules(
        odoo_path or "", [enterprise] if enterprise else [], [module_name]
    )
    if missing:
        return False, f"Module '{module_name}' not found in the known addons paths."

    detected_version, branch = get_db_version_and_branch(db_name)
    version = (version or detected_version or "19").strip()
    branch = branch or ("19.0" if version == "19" else "18.0")

    python_exe = "python3"
    if branch:
        pyenv_env = get_pyenv_for_branch(branch)
        pyenv_root = get_pyenv_root() or os.environ.get("PYENV_ROOT", os.path.expanduser("~/.pyenv"))
        venv_python = Path(pyenv_root) / "versions" / pyenv_env / "bin" / "python3"
        if venv_python.exists():
            python_exe = str(venv_python)

    # La langue doit être chargée/active sur la base avant de pouvoir en exporter
    # les traductions (sinon odoo-bin i18n export échoue avec "No valid language").
    preload_cmd = [
        python_exe, str(odoo_bin),
        f"--addons-path={addons_path}",
        "-d", db_name,
        f"--load-language={lang}",
        "--stop-after-init",
        "--no-http",
    ]
    if on_output:
        on_output(f"$ {' '.join(preload_cmd)}")
    code, out = run_cmd_streaming(preload_cmd, cwd=str(core_path), on_output=on_output)
    if code != 0:
        return False, (out or "Failed to load the language").strip()[-2000:]

    tmp_dir = Path(tempfile.mkdtemp(prefix="odev-i18n-"))
    po_path = tmp_dir / f"{module_name}_{lang}.po"
    if version == "18":
        cmd = [
            python_exe, str(odoo_bin),
            "--addons-path", addons_path,
            "-d", db_name,
            f"--language={lang}",
            f"--i18n-export={po_path}",
            "--modules", module_name,
            "--stop-after-init",
        ]
    else:
        cmd = [
            python_exe, str(odoo_bin),
            f"--addons-path={addons_path}",
            "i18n", "export",
            "-d", db_name,
            "-l", lang,
            "-o", str(po_path),
            module_name,
        ]
    if on_output:
        on_output(f"$ {' '.join(cmd)}")
    code, out = run_cmd_streaming(cmd, cwd=str(core_path), on_output=on_output)
    if code != 0 or not po_path.exists():
        return False, (out or ".po export failed").strip()[-2000:]
    return True, str(po_path)


def install_claude_cli_in_terminal() -> tuple[bool, str]:
    """Ouvre le terminal configuré et lance l'installeur officiel de Claude Code."""
    return _launch_in_terminal("curl -fsSL https://claude.ai/install.sh | bash", cwd=str(Path.home()))


def clear_module_locks(db_name: str) -> bool:
    """Nettoie les verrous de modules Odoo."""
    if not db_exists(db_name):
        return True
    psql = _find_psql()
    code, _, _ = run_cmd([
        psql, "-d", db_name,
        "-c",
        # 'to upgrade' / 'to remove' modules are installed: putting them back to 'uninstalled'
        # would drop them (and everything depending on them) from the registry.
        "UPDATE ir_module_module SET state = 'installed' WHERE state IN ('to upgrade', 'to remove');"
        "UPDATE ir_module_module SET state = 'uninstalled' WHERE state = 'to install';",
    ])
    return code == 0
