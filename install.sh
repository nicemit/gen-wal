#!/usr/bin/env bash
# Gen-Wal installer.
#
#   curl -fsSL https://gen-wal.carboralabs.com/install | bash
#   curl -fsSL https://gen-wal.carboralabs.com/install | bash -s -- --version 2.0.0 --mcp
#
# Installs a published GitHub release (the latest stable release by default),
# never an unreleased branch. Run with --help for all options.

# Everything lives in main() so a piped download is fully read before any of
# it runs, and prompts read from /dev/tty instead of the piped script.
main() {
set -euo pipefail

REPO="nicemit/gen-wal"
GITHUB_API="https://api.github.com/repos/$REPO"
RELEASES_URL="https://github.com/$REPO/releases"
INSTALL_DIR="$HOME/.gen-wal"
CONFIG_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/genwal"
CONFIG_DEST="$CONFIG_DIR/config.json"
SYSTEMD_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
CLI_DEST="$HOME/.local/bin"
BASH_COMP_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/bash-completion/completions"

RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m'
log()  { echo -e "${GREEN}[GEN-WAL]${NC} $*"; }
warn() { echo -e "${YELLOW}[WARN]${NC} $*" >&2; }
die()  { echo -e "${RED}[ERROR]${NC} $*" >&2; exit 1; }

usage() {
    cat <<'EOF'
Gen-Wal installer

Usage: install.sh [options]

Options:
  --version VERSION   Install a specific release, e.g. 2.0.0 (default: latest stable)
  --mcp               Also install MCP support for AI agents (OpenCode, Claude Code, ...)
  --no-mcp            Do not install MCP support
  --provider NAME     Image provider: openrouter (default), pollinations or local
  --schedule HH:MM    Daily refresh time (default 06:30, or the current schedule)
  --yes, --non-interactive
                      Never prompt; use options and defaults
  --source DIR        Development: install in place from a local checkout
  -h, --help          Show this help

Installer variables (same meaning as the options):
  GENWAL_VERSION, GENWAL_MCP=1|0, GENWAL_SCHEDULE=HH:MM, GENWAL_NONINTERACTIVE=1

API keys are never read from options or environment variables. The interactive
installer asks for the selected provider's key without echoing it; otherwise add
it later with: genwal ai key set --provider openrouter
EOF
}

# ---------------------------------------------------------------- options
VERSION="${GENWAL_VERSION:-}"
MCP_CHOICE="${GENWAL_MCP:-}"
SCHEDULE="${GENWAL_SCHEDULE:-}"
NONINTERACTIVE="${GENWAL_NONINTERACTIVE:-0}"
PROVIDER_CHOICE=""
SOURCE_DIR=""

while [ "$#" -gt 0 ]; do
    case "$1" in
        --version)
            [ "$#" -ge 2 ] || die "--version needs a value, e.g. --version 2.0.0"
            VERSION="$2"; shift 2 ;;
        --version=*) VERSION="${1#*=}"; shift ;;
        --mcp) MCP_CHOICE=1; shift ;;
        --no-mcp) MCP_CHOICE=0; shift ;;
        --provider)
            [ "$#" -ge 2 ] || die "--provider needs a value: openrouter, pollinations or local"
            PROVIDER_CHOICE="$2"; shift 2 ;;
        --provider=*) PROVIDER_CHOICE="${1#*=}"; shift ;;
        --schedule)
            [ "$#" -ge 2 ] || die "--schedule needs a value, e.g. --schedule 06:30"
            SCHEDULE="$2"; shift 2 ;;
        --schedule=*) SCHEDULE="${1#*=}"; shift ;;
        --yes|-y|--non-interactive) NONINTERACTIVE=1; shift ;;
        --source)
            [ "$#" -ge 2 ] || die "--source needs a directory"
            SOURCE_DIR="$2"; shift 2 ;;
        -h|--help) usage; exit 0 ;;
        *) die "Unknown option: $1 (see --help)" ;;
    esac
done

case "$MCP_CHOICE" in
    ""|1|0) ;;
    y|Y|yes|true) MCP_CHOICE=1 ;;
    n|N|no|false) MCP_CHOICE=0 ;;
    *) die "GENWAL_MCP must be 1 or 0, got '$MCP_CHOICE'" ;;
esac
case "$NONINTERACTIVE" in
    1|true|yes) NONINTERACTIVE=1 ;;
    *) NONINTERACTIVE=0 ;;
esac
case "$PROVIDER_CHOICE" in
    ""|openrouter|pollinations|local) ;;
    *) die "Unknown image provider '$PROVIDER_CHOICE'; use openrouter, pollinations or local" ;;
esac

# Prompts need a terminal; without one the installer runs non-interactively.
if [ "$NONINTERACTIVE" -eq 0 ] && ! { : </dev/tty; } 2>/dev/null; then
    NONINTERACTIVE=1
fi

ask() {
    # ask VAR "prompt"
    local __var="$1" __prompt="$2" __answer=""
    if [ "$NONINTERACTIVE" -eq 1 ]; then
        printf -v "$__var" '%s' ""
        return 0
    fi
    read -r -p "$__prompt" __answer </dev/tty || true
    printf -v "$__var" '%s' "$__answer"
}

# ---------------------------------------------------------------- prerequisites
need_python() {
    command -v python3 >/dev/null 2>&1 && python3 -c 'import venv, ensurepip' >/dev/null 2>&1
}
if ! need_python || ! command -v curl >/dev/null 2>&1 || ! command -v tar >/dev/null 2>&1; then
    if command -v apt-get >/dev/null 2>&1; then
        log "Installing system dependencies (python3, python3-venv, curl)..."
        SUDO=""
        command -v sudo >/dev/null 2>&1 && SUDO="sudo"
        $SUDO apt-get update -qq
        $SUDO apt-get install -y -qq python3 python3-venv python3-pip curl tar
    fi
fi
command -v python3 >/dev/null 2>&1 || die "python3 is required"
command -v curl >/dev/null 2>&1 || die "curl is required"
command -v tar >/dev/null 2>&1 || die "tar is required"

# ---------------------------------------------------------------- release selection
json_field() {
    python3 -c 'import json, sys
try:
    value = json.load(sys.stdin).get(sys.argv[1])
except Exception:
    value = None
print(value if isinstance(value, str) else "")' "$1"
}

TAG=""
resolve_release() {
    local release_json="" candidate requested
    if [ -n "$VERSION" ]; then
        requested="${VERSION#genwalv}"
        requested="${requested#v}"
        [[ "$requested" =~ ^[0-9A-Za-z][0-9A-Za-z.+-]*$ ]] || die "Invalid version '$VERSION'"
        for candidate in "genwalv$requested" "v$requested" "$requested"; do
            if release_json="$(curl -fsSL -H 'Accept: application/vnd.github+json' \
                "$GITHUB_API/releases/tags/$candidate" 2>/dev/null)"; then
                TAG="$(printf '%s' "$release_json" | json_field tag_name)"
                [ -n "$TAG" ] && break
            fi
        done
        [ -n "$TAG" ] || die "Gen-Wal release '$VERSION' was not found. See available releases: $RELEASES_URL"
    else
        release_json="$(curl -fsSL -H 'Accept: application/vnd.github+json' \
            "$GITHUB_API/releases/latest" 2>/dev/null)" \
            || die "Could not find a published Gen-Wal release (GitHub API unreachable or no releases). See $RELEASES_URL"
        TAG="$(printf '%s' "$release_json" | json_field tag_name)"
        [ -n "$TAG" ] || die "The latest Gen-Wal release has no tag name. See $RELEASES_URL"
    fi
}

version_label() {
    local label="${1#genwalv}"
    echo "${label#v}"
}

WORK_DIR=""
cleanup() { [ -n "$WORK_DIR" ] && rm -rf "$WORK_DIR"; }
trap cleanup EXIT

if [ -n "$SOURCE_DIR" ]; then
    PROJECT_DIR="$(cd "$SOURCE_DIR" && pwd)" || die "Source directory not found: $SOURCE_DIR"
    [ -f "$PROJECT_DIR/src/version.py" ] || die "$PROJECT_DIR is not a Gen-Wal checkout"
    LABEL="$(sed -n 's/^__version__ = "\(.*\)"/\1/p' "$PROJECT_DIR/src/version.py")"
    log "Installing Gen-Wal $LABEL from local source $PROJECT_DIR (development)"
    # Save the current wallpaper and Gen-Wal state before changing anything.
    if [ -f "$PROJECT_DIR/src/services/install_state.py" ]; then
        PYTHONPATH="$PROJECT_DIR" python3 -m src.services.install_state capture \
            --no-install --target-version "$LABEL" >/dev/null 2>&1 \
            || warn "Could not save the restore snapshot; 'genwal restore' will not be available."
    fi
else
    resolve_release
    LABEL="$(version_label "$TAG")"
    log "Installing Gen-Wal $LABEL (release $TAG)"

    WORK_DIR="$(mktemp -d)"
    curl -fsSL "https://github.com/$REPO/archive/refs/tags/$TAG.tar.gz" -o "$WORK_DIR/release.tar.gz" \
        || die "Could not download release $TAG from GitHub"
    mkdir -p "$WORK_DIR/extract"
    tar -xzf "$WORK_DIR/release.tar.gz" -C "$WORK_DIR/extract" || die "Release archive $TAG is damaged"
    RELEASE_TREE="$(find "$WORK_DIR/extract" -mindepth 1 -maxdepth 1 -type d | head -n 1)"
    [ -n "$RELEASE_TREE" ] || die "Release archive $TAG is empty"
    if [ ! -f "$RELEASE_TREE/src/version.py" ] || [ ! -f "$RELEASE_TREE/src/cli.py" ]; then
        die "Gen-Wal $LABEL predates this installer and cannot be installed with it. Install a newer release (see $RELEASES_URL)."
    fi

    # Save the current wallpaper, Gen-Wal files and previous release before
    # swapping anything, so 'genwal restore' can roll back to this point.
    PREVIOUS_VERSION=""
    if [ -f "$INSTALL_DIR/src/version.py" ]; then
        PREVIOUS_VERSION="$(sed -n 's/^__version__ = "\(.*\)"/\1/p' "$INSTALL_DIR/src/version.py")"
    fi
    if [ -f "$RELEASE_TREE/src/services/install_state.py" ]; then
        if [ -n "$PREVIOUS_VERSION" ]; then
            PYTHONPATH="$RELEASE_TREE" python3 -m src.services.install_state capture \
                --install-dir "$INSTALL_DIR" --target-version "$LABEL" \
                --previous-version "$PREVIOUS_VERSION" >/dev/null 2>&1
        else
            PYTHONPATH="$RELEASE_TREE" python3 -m src.services.install_state capture \
                --install-dir "$INSTALL_DIR" --target-version "$LABEL" >/dev/null 2>&1
        fi || warn "Could not save the restore snapshot; 'genwal restore' will not be available."
    fi

    # Swap in the new release, keeping the existing virtual environment.
    PREVIOUS=""
    if [ -d "$INSTALL_DIR" ]; then
        PREVIOUS="$INSTALL_DIR.previous"
        rm -rf "$PREVIOUS"
        mv "$INSTALL_DIR" "$PREVIOUS"
    fi
    mkdir -p "$(dirname "$INSTALL_DIR")"
    mv "$RELEASE_TREE" "$INSTALL_DIR"
    if [ -n "$PREVIOUS" ] && [ -d "$PREVIOUS/venv" ]; then
        mv "$PREVIOUS/venv" "$INSTALL_DIR/venv"
    fi
    printf '%s\n' "$TAG" > "$INSTALL_DIR/.genwal-release"
    PROJECT_DIR="$INSTALL_DIR"
fi
cd "$PROJECT_DIR"

# ---------------------------------------------------------------- questions
EXISTING_TIME=""
if [ -f "$SYSTEMD_DIR/gen-wal.timer" ]; then
    EXISTING_TIME="$(sed -n 's/^OnCalendar=\*-\*-\* \([0-9][0-9]:[0-9][0-9]\):00$/\1/p' "$SYSTEMD_DIR/gen-wal.timer" | head -n 1)"
fi
RUN_AT="${SCHEDULE:-${EXISTING_TIME:-06:30}}"
if [[ "$RUN_AT" =~ ^[0-9]:[0-9]{2}$ ]]; then
    RUN_AT="0$RUN_AT"
fi
[[ "$RUN_AT" =~ ^([01][0-9]|2[0-3]):[0-5][0-9]$ ]] || die "Invalid time '$RUN_AT'; use HH:MM, e.g. 06:30"

if [ -z "$MCP_CHOICE" ]; then
    MCP_ANSWER=""
    ask MCP_ANSWER "Install MCP support for AI agents such as OpenCode and Claude Code? [y/N] "
    case "$MCP_ANSWER" in
        y|Y|yes|YES|Yes) MCP_CHOICE=1 ;;
        *) MCP_CHOICE=0 ;;
    esac
fi

# ---------------------------------------------------------------- python environment
log "Setting up the Python environment..."
[ -x venv/bin/python ] || python3 -m venv venv || die "Could not create a virtual environment (install python3-venv)"
PYTHON_EXEC="$PROJECT_DIR/venv/bin/python"
"$PYTHON_EXEC" -m pip install --quiet --upgrade pip >/dev/null 2>&1 || true
"$PYTHON_EXEC" -m pip install --quiet -r requirements.txt || die "Installing Python dependencies failed"

MCP_STATUS="not installed"
if [ "$MCP_CHOICE" -eq 1 ]; then
    log "Installing MCP support..."
    if "$PYTHON_EXEC" -m pip install --quiet -r requirements-mcp.txt \
        && "$PYTHON_EXEC" -c "import mcp.server.mcpserver" >/dev/null 2>&1; then
        MCP_STATUS="installed"
    else
        MCP_STATUS="failed"
        warn "MCP support could not be installed. Gen-Wal itself is installed; retry with:"
        warn "  $PYTHON_EXEC -m pip install -r $PROJECT_DIR/requirements-mcp.txt"
    fi
elif "$PYTHON_EXEC" -c "import mcp.server.mcpserver" >/dev/null 2>&1; then
    MCP_STATUS="installed"
fi

# ---------------------------------------------------------------- configuration
"$PYTHON_EXEC" -c "from src.config import ensure_xdg_dirs; ensure_xdg_dirs()"
CONFIG_WAS_CREATED=0
if [ ! -f "$CONFIG_DEST" ]; then
    mkdir -p "$CONFIG_DIR"
    chmod 700 "$CONFIG_DIR"
    install -m 600 "$PROJECT_DIR/config.example.json" "$CONFIG_DEST"
    CONFIG_WAS_CREATED=1
    log "Created configuration: $CONFIG_DEST"
fi
chmod 700 "$CONFIG_DIR" 2>/dev/null || true
chmod 600 "$CONFIG_DEST" 2>/dev/null || true
if [ "$CONFIG_WAS_CREATED" -eq 1 ]; then
    "$PYTHON_EXEC" -c "from src.content import ContentService; ContentService().ensure_local_initialized()"
fi

# ---------------------------------------------------------------- image provider
# A fresh config selects OpenRouter; upgrades keep the configured provider and
# keys unless --provider is given. Keys are only read by Gen-Wal itself, from
# the terminal without echo, and stored in the config file.
if [ "$CONFIG_WAS_CREATED" -eq 1 ] || [ -n "$PROVIDER_CHOICE" ]; then
    if [ "$NONINTERACTIVE" -eq 0 ]; then
        echo ""
        "$PYTHON_EXEC" src/cli.py ai configure ${PROVIDER_CHOICE:+--provider "$PROVIDER_CHOICE"} </dev/tty \
            || warn "Image provider setup did not finish; run it later with: genwal ai configure"
    elif [ -n "$PROVIDER_CHOICE" ]; then
        "$PYTHON_EXEC" src/cli.py ai provider "$PROVIDER_CHOICE" >/dev/null \
            || warn "Could not select the image provider; run: genwal ai provider $PROVIDER_CHOICE"
    fi
fi
AI_SUMMARY="$("$PYTHON_EXEC" src/cli.py ai status --short 2>/dev/null || echo "see: genwal ai status")"

# ---------------------------------------------------------------- systemd
mkdir -p "$SYSTEMD_DIR"
cat > "$SYSTEMD_DIR/gen-wal.service" <<EOF
[Unit]
Description=Gen-Wal Wallpaper Generator
After=network-online.target
Wants=network-online.target

[Service]
Type=oneshot
WorkingDirectory=$PROJECT_DIR
ExecStart=$PYTHON_EXEC src/cli.py run
${XDG_CONFIG_HOME:+Environment=XDG_CONFIG_HOME=$XDG_CONFIG_HOME}
Environment=DISPLAY=:0
Environment=DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/$(id -u)/bus

[Install]
WantedBy=default.target
EOF
cat > "$SYSTEMD_DIR/gen-wal.timer" <<EOF
[Unit]
Description=Run Gen-Wal daily at $RUN_AT

[Timer]
OnCalendar=*-*-* $RUN_AT:00
Persistent=true

[Install]
WantedBy=timers.target
EOF
if command -v systemctl >/dev/null 2>&1 \
    && systemctl --user daemon-reload >/dev/null 2>&1 \
    && systemctl --user enable --now gen-wal.timer >/dev/null 2>&1; then
    log "Daily refresh scheduled at $RUN_AT"
else
    warn "Could not enable the systemd user timer; run 'genwal schedule set $RUN_AT' from your desktop session."
fi

# ---------------------------------------------------------------- CLI
mkdir -p "$CLI_DEST" "$BASH_COMP_DIR"
sed "s|INSTALL_DIR=\"\$HOME/.gen-wal\"|INSTALL_DIR=\"$PROJECT_DIR\"|g" "$PROJECT_DIR/genwal" > "$CLI_DEST/genwal"
chmod +x "$CLI_DEST/genwal"
cp "$PROJECT_DIR/scripts/genwal-completion.bash" "$BASH_COMP_DIR/genwal"
[ -n "${PREVIOUS:-}" ] && rm -rf "$PREVIOUS"
if [[ ":$PATH:" != *":$CLI_DEST:"* ]]; then
    warn "$CLI_DEST is not on your PATH; add it to run 'genwal' directly."
fi

# ---------------------------------------------------------------- summary
echo ""
log "Gen-Wal $LABEL installed 🚀"
echo "   Install dir : $PROJECT_DIR"
echo "   Config      : $CONFIG_DEST"
echo "   Daily run   : $RUN_AT (change with: genwal schedule set HH:MM)"
echo "   Images      : $AI_SUMMARY"
echo "   MCP         : $MCP_STATUS"
echo ""
echo "   genwal run                 # generate and apply a wallpaper now"
echo "   genwal restore             # roll back to the previous wallpaper, state and version"
echo "   genwal ai configure        # change the image provider or its API key"
echo "   genwal composition show    # layout, position and typography"
echo "   genwal --version"
if [ "$MCP_STATUS" = "installed" ]; then
    echo ""
    log "MCP server: genwal mcp (stdio)"
    echo "   MCP dependency is installed. Add this server to your agent:"
    echo "   OpenCode - add to ~/.config/opencode/opencode.json:"
    echo "     { \"mcp\": { \"gen-wal\": { \"type\": \"local\", \"command\": [\"$CLI_DEST/genwal\", \"mcp\"], \"enabled\": true } } }"
    echo "   Claude Code:"
    echo "     claude mcp add gen-wal -- $CLI_DEST/genwal mcp"
    echo "   Any agent (prompt):"
    echo "     Add the Gen-Wal MCP server (https://github.com/nicemit/gen-wal) to my MCP"
    echo "     configuration: local stdio server \"genwal\", command \"$CLI_DEST/genwal\","
    echo "     args [\"mcp\"], enabled. Leave other MCP servers unchanged."
    echo "   Docs:"
    echo "     https://github.com/nicemit/gen-wal/blob/main/docs/MCP.md"
elif [ "$MCP_CHOICE" -eq 0 ]; then
    echo "   MCP for AI agents is optional; add it later by re-running the installer with --mcp."
fi
}

main "$@"
