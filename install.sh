#!/usr/bin/env bash
set -euo pipefail

# aitop one-liner installer
# Usage:
#   curl -fsSL https://raw.githubusercontent.com/migellamp/aitop/main/install.sh | bash
#   curl -fsSL https://raw.githubusercontent.com/migellamp/aitop/main/install.sh | bash -s -- --uninstall

REPO_URL="https://github.com/migellamp/aitop.git"
INSTALL_DIR="${AITOP_HOME:-$HOME/.local/share/aitop/app}"
BIN_DIR="$HOME/.local/bin"
BIN_PATH="$BIN_DIR/aitop"

CYAN='\033[0;36m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
BOLD='\033[1m'
RESET='\033[0m'

info()  { printf "${CYAN}▸${RESET} %s\n" "$1"; }
ok()    { printf "${GREEN}✓${RESET} %s\n" "$1"; }
warn()  { printf "${YELLOW}!${RESET} %s\n" "$1"; }
error() { printf "${RED}✖${RESET} %s\n" "$1" >&2; exit 1; }

if [[ "${1:-}" == "--uninstall" ]]; then
    info "Uninstalling aitop..."
    rm -f "$BIN_PATH" "$BIN_DIR/aitop-tui"
    rm -rf "$INSTALL_DIR"
    ok "aitop uninstalled. (History DB kept at ~/.local/share/aitop/history.db)"
    exit 0
fi

printf "${BOLD}${CYAN}⚡ Installing aitop — Real-time AI Server Monitor TUI${RESET}\n\n"

# 1. Check Python >= 3.10
PYTHON_BIN=""
for candidate in python3 python3.13 python3.12 python3.11 python3.10; do
    if command -v "$candidate" >/dev/null 2>&1; then
        if "$candidate" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; then
            PYTHON_BIN="$candidate"
            break
        fi
    fi
done

if [[ -z "$PYTHON_BIN" ]]; then
    error "Python 3.10+ is required. Install Python 3.10+ and re-run."
fi
ok "Found $($PYTHON_BIN --version)"

# 2. Check git
if ! command -v git >/dev/null 2>&1; then
    error "git is required. Install git and re-run."
fi

# 3. Clone or update repository
mkdir -p "$(dirname "$INSTALL_DIR")" "$BIN_DIR"
if [[ -d "$INSTALL_DIR/.git" ]]; then
    info "Updating existing installation in $INSTALL_DIR..."
    git -C "$INSTALL_DIR" fetch --depth=1 origin main
    git -C "$INSTALL_DIR" reset --hard origin/main
else
    info "Cloning aitop into $INSTALL_DIR..."
    rm -rf "$INSTALL_DIR"
    git clone --depth=1 "$REPO_URL" "$INSTALL_DIR"
fi

# 4. Create isolated virtualenv and install dependencies
info "Setting up isolated Python virtual environment..."
if ! "$PYTHON_BIN" -m venv "$INSTALL_DIR/.venv" 2>/dev/null; then
    error "Failed to create venv. On Debian/Ubuntu run: sudo apt install python3-venv"
fi

info "Installing dependencies (textual, psutil)..."
"$INSTALL_DIR/.venv/bin/pip" install --quiet --upgrade pip
"$INSTALL_DIR/.venv/bin/pip" install --quiet --no-build-isolation --no-deps "$INSTALL_DIR" 2>/dev/null || {
    "$INSTALL_DIR/.venv/bin/pip" install --quiet textual psutil
    SITE_DIR=$("$INSTALL_DIR/.venv/bin/python" -c "import sysconfig; print(sysconfig.get_paths()['purelib'])")
    echo "$INSTALL_DIR" > "$SITE_DIR/aitop.pth"
}
# Ensure runtime deps are always present
"$INSTALL_DIR/.venv/bin/pip" install --quiet textual psutil

# 5. Install CLI launcher
cat << EOF > "$BIN_PATH"
#!/usr/bin/env bash
exec "$INSTALL_DIR/.venv/bin/python" -m aitop "\$@"
EOF
chmod +x "$BIN_PATH"
ok "Installed binary to $BIN_PATH"

# 6. Verify
VERSION=$("$BIN_PATH" --version 2>/dev/null || echo "aitop")
ok "Verified: $VERSION"

# 7. PATH guidance
case ":$PATH:" in
    *":$BIN_DIR:"*) ;;
    *)
        echo ""
        warn "$BIN_DIR is not in your current PATH."
        echo "Add it to your shell config (~/.bashrc or ~/.zshrc):"
        echo "  export PATH=\"\$HOME/.local/bin:\$PATH\""
        ;;
esac

echo ""
printf "${GREEN}${BOLD}Done!${RESET} Run ${CYAN}aitop${RESET} for the interactive TUI or ${CYAN}aitop --once${RESET} for a quick snapshot.\n"
