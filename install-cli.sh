#!/bin/bash
# Installs the `odoodb` command (~/.local/bin/odoodb, runs this clone) and the Claude Code skill
# that explains how to use it. No MCP server: older versions' one is removed. Safe to run again.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
PY="$HERE/venv/bin/python"
[[ -x "$PY" ]] || PY="$(command -v python3)"

mkdir -p "$HOME/.local/bin"
cat > "$HOME/.local/bin/odoodb" <<EOF
#!/bin/bash
exec "$PY" "$HERE/odoodb.py" "\$@"
EOF
chmod +x "$HOME/.local/bin/odoodb"
echo "✓ odoodb → $HOME/.local/bin/odoodb"
# ~/.local/bin is not in macOS's default PATH: add it to the login shell profiles (once).
PATH_LINE='export PATH="$HOME/.local/bin:$PATH"  # odoodb'
profiles=("$HOME/.zprofile")
if [[ -f "$HOME/.bash_profile" || "${SHELL:-}" == */bash ]]; then profiles+=("$HOME/.bash_profile"); fi
for profile in "${profiles[@]}"; do
  if ! grep -qs '\.local/bin' "$profile"; then
    printf '\n%s\n' "$PATH_LINE" >> "$profile"
    echo "✓ ~/.local/bin added to the PATH in ${profile/#$HOME/~} (new terminals)"
  fi
done

# Claude Code skill: how to use the `odoodb` command (symlink: updates with the clone)
mkdir -p "$HOME/.claude/skills"
rm -rf "$HOME/.claude/skills/odoo-db"
ln -s "$HERE/agent/skills/odoo-db" "$HOME/.claude/skills/odoo-db"
echo "✓ Claude Code skill → ~/.claude/skills/odoo-db"

# Older versions installed a Claude Desktop MCP server: remove it
DESKTOP_CFG="$HOME/Library/Application Support/Claude/claude_desktop_config.json"
if [[ -f "$DESKTOP_CFG" ]] && grep -q '"odoo-databases"' "$DESKTOP_CFG"; then
  "$PY" - "$DESKTOP_CFG" <<'PYEOF'
import json, sys
path = sys.argv[1]
try:
    cfg = json.load(open(path))
except ValueError:
    sys.exit(0)
if cfg.get("mcpServers", {}).pop("odoo-databases", None) is not None:
    json.dump(cfg, open(path, "w"), indent=2)
    print("✓ Claude Desktop MCP server 'odoo-databases' removed")
PYEOF
fi
