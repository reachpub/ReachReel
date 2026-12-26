#!/usr/bin/env bash
# ReachReel automated installer & initializer for Apple Silicon macOS.
# Usage:
#   ./install.sh [options]
#   curl -fsSL https://raw.githubusercontent.com/reachpub/ReachReel/main/install.sh | bash

set -euo pipefail

INSTALL_DIR="$HOME/.local/share/reachreel"
WORKSPACE=""
UI_LANG=""
CONTENT_LANG=""
MODEL_PROFILE=""
INSTALL_TTS_EN=""
SKIP_OLLAMA=0
NON_INTERACTIVE=0
DRY_RUN=0
LINK_GLOBAL=""

TOTAL_STEPS=7
CURRENT_STEP=0

UV_INSTALL_URL="https://astral.sh/uv/install.sh"
OLLAMA_INSTALL_URL="https://ollama.com/install.sh"
FFMPEG_STATIC_URL="https://github.com/aagedal/ffmpeg-apple-silicon/releases/download/v9.0.2-1/ffmpeg-9.0.2-full-macos-arm64.zip"
# The checksum below makes every mirror safe: wrong bytes are rejected, not installed.
FFMPEG_STATIC_MIRROR="https://ghfast.top/https://github.com/aagedal/ffmpeg-apple-silicon/releases/download/v9.0.2-1/ffmpeg-9.0.2-full-macos-arm64.zip"
FFMPEG_STATIC_SHA256="004ed3719259c9ce973b82ae399ada187bba62b2eba0c09e7751524b15cbaec3"

# ---------- terminal styling ----------

if [[ -t 1 && -z "${NO_COLOR:-}" ]]; then
  C_RESET=$'\033[0m'
  C_BOLD=$'\033[1m'
  C_DIM=$'\033[2m'
  C_CYAN=$'\033[36m'
  C_BLUE=$'\033[34m'
  C_GREEN=$'\033[32m'
  C_YELLOW=$'\033[33m'
  C_RED=$'\033[31m'
  IS_TTY=1
else
  C_RESET=""
  C_BOLD=""
  C_DIM=""
  C_CYAN=""
  C_BLUE=""
  C_GREEN=""
  C_YELLOW=""
  C_RED=""
  IS_TTY=0
fi

# ---------- bilingual helper ----------

is_zh() {
  [[ "${UI_LANG}" == "zh-CN" ]]
}

msg() {
  local en="$1"
  local zh="$2"
  if is_zh; then
    printf "%s" "$zh"
  else
    printf "%s" "$en"
  fi
}

# ---------- banner & progress UI ----------

print_banner() {
  printf "\n%s%s" "${C_BOLD}" "${C_CYAN}"
  cat <<'EOF'
  ____                 _     ____            _
 |  _ \ ___  __ _  ___| |__ |  _ \ ___  ___| |
 | |_) / _ \/ _` |/ __| '_ \| |_) / _ \/ _ \ |
 |  _ <  __/ (_| | (__| | | |  _ <  __/  __/ |
 |_| \_\___|\__,_|\___|_| |_|_| \_\___|\___|_|
EOF
  printf "%s" "${C_RESET}"
  printf "  %s%s%s\n" "${C_DIM}" \
    "$(msg 'Local-First Video Narration Pipeline for Apple Silicon Mac' 'Apple Silicon Mac 本地视频解说全自动流水线')" \
    "${C_RESET}"
  printf "  %s──────────────────────────────────────────────────────────%s\n\n" "${C_DIM}" "${C_RESET}"
}

draw_progress_bar() {
  local step="$1"
  local total="$2"
  local width=24
  local filled=$(( step * width / total ))
  local empty=$(( width - filled ))
  local pct=$(( step * 100 / total ))
  local bar=""
  local i
  for (( i = 0; i < filled; i++ )); do bar+="█"; done
  for (( i = 0; i < empty; i++ )); do bar+="░"; done
  printf "%s[%s]%s %3d%%" "${C_CYAN}" "${bar}" "${C_RESET}" "${pct}"
}

step_header() {
  CURRENT_STEP=$(( CURRENT_STEP + 1 ))
  local title_en="$1"
  local title_zh="$2"
  printf "\n"
  draw_progress_bar "${CURRENT_STEP}" "${TOTAL_STEPS}"
  printf "  %s[%d/%d] %s%s\n" "${C_BOLD}" "${CURRENT_STEP}" "${TOTAL_STEPS}" "$(msg "$title_en" "$title_zh")" "${C_RESET}"
}

info() {
  printf "  %s•%s %s\n" "${C_CYAN}" "${C_RESET}" "$1"
}

ok() {
  printf "  %s✓%s %s\n" "${C_GREEN}" "${C_RESET}" "$1"
}

warn() {
  printf "  %s!%s %s\n" "${C_YELLOW}" "${C_RESET}" "$1"
}

fail() {
  printf "  %s✗%s %s\n" "${C_RED}" "${C_RESET}" "$1" >&2
  exit 1
}

_SPINNER_PID=""
_SPINNER_LOG=""

_cleanup_spinner() {
  if [[ -n "${_SPINNER_PID}" ]]; then
    kill "${_SPINNER_PID}" 2>/dev/null || true
    wait "${_SPINNER_PID}" 2>/dev/null || true
    _SPINNER_PID=""
  fi
  if [[ -n "${_SPINNER_LOG}" ]]; then
    rm -f "${_SPINNER_LOG}"
    _SPINNER_LOG=""
  fi
}

trap '_cleanup_spinner; exit 130' INT TERM

run_with_spinner() {
  local label="$1"
  shift
  if (( DRY_RUN )); then
    info "[dry-run] $label -> $*"
    return 0
  fi
  local logfile
  logfile="$(mktemp -t reachreel-install.XXXXXX)"
  _SPINNER_LOG="$logfile"
  local start_ts
  start_ts="$(date +%s)"

  if (( IS_TTY )); then
    "$@" >"$logfile" 2>&1 &
    local pid=$!
    _SPINNER_PID="$pid"
    local frames=('⠋' '⠙' '⠹' '⠸' '⠼' '⠴' '⠦' '⠧' '⠇' '⠏')
    local idx=0
    while kill -0 "$pid" 2>/dev/null; do
      local now_ts elapsed
      now_ts="$(date +%s)"
      elapsed=$(( now_ts - start_ts ))
      printf "\r  %s%s%s %s %s(%ds)%s   " \
        "${C_CYAN}" "${frames[$idx]}" "${C_RESET}" "$label" "${C_DIM}" "$elapsed" "${C_RESET}"
      idx=$(( (idx + 1) % ${#frames[@]} ))
      sleep 0.12
    done
    local rc=0
    wait "$pid" || rc=$?
    _SPINNER_PID=""
    local elapsed=$(( $(date +%s) - start_ts ))
    if (( rc == 0 )); then
      printf "\r  %s✓%s %s %s(%ds)%s\n" "${C_GREEN}" "${C_RESET}" "$label" "${C_DIM}" "$elapsed" "${C_RESET}"
      rm -f "$logfile"
      _SPINNER_LOG=""
      return 0
    else
      printf "\r  %s✗%s %s %s(%ds)%s\n" "${C_RED}" "${C_RESET}" "$label" "${C_DIM}" "$elapsed" "${C_RESET}"
      printf "\n%s--- Command output tail ---%s\n" "${C_DIM}" "${C_RESET}" >&2
      tail -n 25 "$logfile" >&2
      rm -f "$logfile"
      _SPINNER_LOG=""
      return "$rc"
    fi
  else
    info "$label ..."
    if "$@" >"$logfile" 2>&1; then
      local elapsed=$(( $(date +%s) - start_ts ))
      ok "$label (${elapsed}s)"
      rm -f "$logfile"
      _SPINNER_LOG=""
      return 0
    else
      local rc=$?
      tail -n 25 "$logfile" >&2
      rm -f "$logfile"
      _SPINNER_LOG=""
      return "$rc"
    fi
  fi
}

# ---------- interactive prompt helpers ----------

can_prompt() {
  (( NON_INTERACTIVE == 0 )) && (: </dev/tty) 2>/dev/null
}

prompt_choice() {
  local prompt_text="$1"
  local default_val="$2"
  local answer=""
  if ! can_prompt; then
    printf "%s" "$default_val"
    return 0
  fi
  printf "  %s?%s %s %s[%s]%s: " "${C_BLUE}" "${C_RESET}" "$prompt_text" "${C_DIM}" "$default_val" "${C_RESET}" >/dev/tty
  read -r answer </dev/tty || answer=""
  if [[ -z "$answer" ]]; then
    printf "%s" "$default_val"
  else
    printf "%s" "$answer"
  fi
}

prompt_yes_no() {
  local prompt_text="$1"
  local default_yn="$2" # y or n
  if ! can_prompt; then
    [[ "$default_yn" == "y" ]]
    return $?
  fi
  local hint="Y/n"
  [[ "$default_yn" == "n" ]] && hint="y/N"
  local answer=""
  printf "  %s?%s %s %s[%s]%s: " "${C_BLUE}" "${C_RESET}" "$prompt_text" "${C_DIM}" "$hint" "${C_RESET}" >/dev/tty
  read -r answer </dev/tty || answer=""
  answer="${answer:-$default_yn}"
  case "$answer" in
    y|Y|yes|YES|是) return 0 ;;
    *) return 1 ;;
  esac
}

# ---------- dependency helpers ----------

available_gb() {
  local kb
  kb="$(df -Pk "$1" 2>/dev/null | awk 'NR==2 {print $4}')"
  if [[ -z "$kb" ]]; then
    printf '0'
    return 0
  fi
  printf '%s' "$(( kb / 1024 / 1024 ))"
}

model_size_gb() {
  case "$1" in
    qwen3-vl:4b*) printf '4' ;;
    qwen3-vl:8b*) printf '7' ;;
    qwen3.5:9b*) printf '8' ;;
    qwen3:30b*) printf '19' ;;
    *) printf '8' ;;
  esac
}

prepend_user_bin() {
  case ":$PATH:" in
    *":$HOME/.local/bin:"*) ;;
    *) export PATH="$HOME/.local/bin:$PATH" ;;
  esac
}

link_homebrew() {
  if [[ -x "/opt/homebrew/bin/brew" ]]; then
    eval "$(/opt/homebrew/bin/brew shellenv)"
  fi
  if [[ -x "/usr/local/bin/brew" ]]; then
    eval "$(/usr/local/bin/brew shellenv)"
  fi
}

ensure_uv() {
  prepend_user_bin
  if command -v uv >/dev/null 2>&1; then
    ok "$(msg "uv found: $(command -v uv)" "已检测到 uv：$(command -v uv)")"
    return 0
  fi
  if (( DRY_RUN )); then
    info "[dry-run] uv missing; would install it from https://astral.sh/uv"
    return 0
  fi
  info "$(msg \
    'Installing uv (downloads and manages Python 3.12; no administrator password needed)...' \
    '正在安装 uv（用于下载和管理 Python 3.12，不需要管理员密码）...')"
  if ! curl -LsSf "$UV_INSTALL_URL" | sh; then
    fail "$(msg \
      'Could not install uv. Check the network or proxy, then run this installer again.' \
      'uv 安装失败。请检查网络或代理，然后重新运行安装器。')"
  fi
  prepend_user_bin
  if ! command -v uv >/dev/null 2>&1; then
    fail "$(msg \
      'uv was installed but is not on PATH yet. Open a new Terminal window and run this installer again.' \
      'uv 已安装，但尚未加入 PATH。请新开一个终端窗口后重新运行安装器。')"
  fi
  ok "$(msg "uv installed: $(command -v uv)" "uv 安装完成：$(command -v uv)")"
}

ffmpeg_has_subtitles() {
  local binary="$1"
  [[ -x "$binary" ]] || return 1
  # No grep -q: it closes the pipe early and pipefail would report ffmpeg's SIGPIPE as failure.
  "$binary" -hide_banner -filters 2>/dev/null | grep -E '^ *[A-Z.]+ +subtitles +' >/dev/null
}

ensure_ffmpeg() {
  # Fixed user-level location so ReachReel can find the binaries regardless of --dir.
  local tool_dir="$HOME/.local/share/reachreel"
  local bundled="$tool_dir/bin/ffmpeg"
  if ffmpeg_has_subtitles "$bundled" && [[ -x "$tool_dir/bin/ffprobe" ]]; then
    ok "$(msg "FFmpeg (libass) ready: ${bundled}" "FFmpeg（含 libass 硬字幕）已就绪：${bundled}")"
    return 0
  fi
  local candidate
  for candidate in \
    "${FFMPEG_FULL:-}" \
    "/opt/homebrew/opt/ffmpeg-full/bin/ffmpeg" \
    "/usr/local/opt/ffmpeg-full/bin/ffmpeg" \
    "$(command -v ffmpeg 2>/dev/null || true)"; do
    [[ -n "$candidate" ]] || continue
    if ffmpeg_has_subtitles "$candidate" && [[ -x "$(dirname "$candidate")/ffprobe" ]]; then
      ok "$(msg "FFmpeg (libass) ready: ${candidate}" "FFmpeg（含 libass 硬字幕）已就绪：${candidate}")"
      return 0
    fi
  done
  if (( DRY_RUN )); then
    info "[dry-run] Install a checksum-verified FFmpeg build into ${tool_dir}/bin"
    return 0
  fi
  # Homebrew is optional: use it only when the user already has it.
  link_homebrew
  if command -v brew >/dev/null 2>&1; then
    if run_with_spinner "$(msg 'Installing ffmpeg-full via Homebrew (this may take a few minutes)' '正在通过 Homebrew 安装 ffmpeg-full（可能需要几分钟）')" \
      brew install ffmpeg-full; then
      local keg_prefix=""
      keg_prefix="$(brew --prefix ffmpeg-full 2>/dev/null || true)"
      local keg_ffmpeg="${keg_prefix:+${keg_prefix}/bin/ffmpeg}"
      if [[ -z "$keg_ffmpeg" || ! -x "$keg_ffmpeg" ]]; then
        if [[ -x "/opt/homebrew/opt/ffmpeg-full/bin/ffmpeg" ]]; then
          keg_ffmpeg="/opt/homebrew/opt/ffmpeg-full/bin/ffmpeg"
        elif [[ -x "/usr/local/opt/ffmpeg-full/bin/ffmpeg" ]]; then
          keg_ffmpeg="/usr/local/opt/ffmpeg-full/bin/ffmpeg"
        fi
      fi
      if [[ -n "$keg_ffmpeg" ]] && ffmpeg_has_subtitles "$keg_ffmpeg" && [[ -x "$(dirname "$keg_ffmpeg")/ffprobe" ]]; then
        return 0
      fi
    fi
    warn "$(msg \
      'Homebrew could not provide ffmpeg-full; downloading the verified build instead.' \
      'Homebrew 未能提供 ffmpeg-full，改用经过校验的构建。')"
  fi
  install_static_ffmpeg "$tool_dir"
}

install_static_ffmpeg() {
  local tool_dir="$1"
  info "$(msg 'Downloading a checksum-verified FFmpeg build (with libass)...' '正在下载经过校验的 FFmpeg（含 libass）...')"
  local cache="$tool_dir/.cache"
  local archive="$cache/ffmpeg-static.zip"
  mkdir -p "$cache" "$tool_dir/bin"
  local source downloaded=0 actual
  for source in "${REACHREEL_FFMPEG_URL:-}" "$FFMPEG_STATIC_URL" "$FFMPEG_STATIC_MIRROR"; do
    [[ -n "$source" ]] || continue
    if ! curl -fL --retry 3 --progress-bar -o "$archive" "$source"; then
      warn "$(msg "Could not download from ${source}" "无法从 ${source} 下载")"
      continue
    fi
    actual="$(shasum -a 256 "$archive" | awk '{print $1}')"
    if [[ "$actual" == "$FFMPEG_STATIC_SHA256" ]]; then
      downloaded=1
      break
    fi
    rm -f "$archive"
    warn "$(msg \
      "Checksum mismatch from ${source}; trying the next source." \
      "${source} 的校验值不符，尝试下一个来源。")"
  done
  if (( downloaded == 0 )); then
    fail "$(msg \
      'Could not download a verified FFmpeg build. Check the network or proxy, then run this installer again.' \
      '未能下载经过校验的 FFmpeg。请检查网络或代理，然后重新运行安装器。')"
  fi
  rm -rf "$cache/package"
  unzip -q "$archive" -d "$cache/package" \
    || fail "$(msg 'Could not unpack FFmpeg.' 'FFmpeg 解压失败。')"
  local extracted
  extracted="$(find "$cache/package" -maxdepth 1 -type d -name 'ffmpeg-*' | head -n 1 || true)"
  if [[ -z "$extracted" ]]; then
    extracted="$(dirname "$(find "$cache/package" -maxdepth 3 -type f -name ffmpeg | head -n 1 || true)")"
  fi
  if [[ -z "$extracted" || ! -x "$extracted/ffmpeg" || ! -x "$extracted/ffprobe" ]]; then
    fail "$(msg 'The FFmpeg package is missing its binaries.' 'FFmpeg 压缩包中缺少可执行文件。')"
  fi
  cp "$extracted/ffmpeg" "$extracted/ffprobe" "$tool_dir/bin/"
  chmod +x "$tool_dir/bin/ffmpeg" "$tool_dir/bin/ffprobe"
  rm -rf "$cache/package" "$archive"
  xattr -d com.apple.quarantine "$tool_dir/bin/ffmpeg" "$tool_dir/bin/ffprobe" 2>/dev/null || true
  ok "$(msg "FFmpeg (libass) installed: ${tool_dir}/bin/ffmpeg" "FFmpeg（含 libass）安装完成：${tool_dir}/bin/ffmpeg")"
}

ensure_ollama() {
  prepend_user_bin
  if command -v ollama >/dev/null 2>&1; then
    ok "$(msg "Ollama found: $(command -v ollama)" "已检测到 Ollama：$(command -v ollama)")"
    return 0
  fi
  if (( DRY_RUN )); then
    info "[dry-run] Ollama missing; would run the official installer from https://ollama.com"
    return 0
  fi
  if ! prompt_yes_no "$(msg \
    'Ollama runs the local models. Install it now? The installer may ask for your administrator password.' \
    'Ollama 用于运行本地模型。现在安装吗？安装过程可能请求管理员密码。')" "y"; then
    warn "$(msg \
      'Skipping Ollama. Local analysis will not work until it is installed (https://ollama.com).' \
      '已跳过 Ollama。安装之前无法进行本地分析（https://ollama.com）。')"
    return 1
  fi
  info "$(msg 'Installing Ollama (official installer)...' '正在安装 Ollama（官方安装器）...')"
  # The official installer needs the terminal for its sudo prompt, so it is not run behind the spinner.
  if ! curl -fsSL "$OLLAMA_INSTALL_URL" | sh; then
    fail "$(msg \
      'Ollama installation did not finish. Install it from https://ollama.com, then run this installer again.' \
      'Ollama 安装未完成。请从 https://ollama.com 安装后重新运行安装器。')"
  fi
  prepend_user_bin
  if ! command -v ollama >/dev/null 2>&1; then
    local app_cli="/Applications/Ollama.app/Contents/Resources/ollama"
    if [[ -x "$app_cli" ]]; then
      mkdir -p "$HOME/.local/bin"
      ln -sf "$app_cli" "$HOME/.local/bin/ollama"
      ok "$(msg "Linked the ollama command into ~/.local/bin" "已将 ollama 命令链接到 ~/.local/bin")"
    else
      fail "$(msg \
        'Ollama was installed but its command is not available. Open the Ollama app once, then run this installer again.' \
        'Ollama 已安装，但命令行不可用。请先打开一次 Ollama 应用，然后重新运行安装器。')"
    fi
  fi
  ok "$(msg "Ollama installed: $(command -v ollama)" "Ollama 安装完成：$(command -v ollama)")"
}

pull_ollama_model() {
  local model="$1"
  local attempt=1
  while (( attempt <= 3 )); do
    if ollama pull "$model"; then
      return 0
    fi
    warn "$(msg \
      "Download interrupted (attempt ${attempt}/3); resuming ${model}..." \
      "下载中断（第 ${attempt}/3 次），正在续传 ${model}...")"
    sleep $(( attempt * 5 ))
    attempt=$(( attempt + 1 ))
  done
  return 1
}

# ---------- argument parsing ----------

usage() {
  cat <<EOF
ReachReel Installer

Usage:
  ./install.sh [options]
  curl -fsSL https://raw.githubusercontent.com/reachpub/ReachReel/main/install.sh | bash -s -- [options]

Options:
  --ui-language zh|en        Installer & default CLI language (auto-detected)
  --content-language zh|en   Default narration & subtitle language (defaults to the installer language)
  --dir PATH                 Install directory (default: ~/.local/share/reachreel)
  --data-dir PATH            Where to keep background music, jobs, and finished videos
                             (default: ~/reach-workspace/reachreel, visible in Finder)
  --models standard|light|skip
                             Ollama model tier to download:
                               standard = qwen3-vl:8b-instruct + qwen3:30b-instruct (32GB+ RAM)
                               light    = qwen3-vl:4b-instruct + qwen3.5:9b (16GB RAM)
                               skip     = skip downloading Ollama models
  --tts-en                   Install optional English Kokoro TTS dependencies (spacy + en_core_web_sm)
  --no-tts-en                Skip optional English Kokoro TTS dependencies
  --skip-ollama              Skip Ollama installation and model pulling
  --link-global              Symlink reachreel into ~/.local/bin/reachreel
  -y, --yes                  Non-interactive mode using smart defaults
  --dry-run                  Preview every step without modifying the system
  -h, --help                 Show this help message

Environment:
  REACHREEL_FFMPEG_URL       Optional source for the verified FFmpeg build. The
                             file must still match the pinned SHA-256.
EOF
}

parse_args() {
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --ui-language)
        shift
        case "${1:-}" in
          zh|zh-CN|zh_CN) UI_LANG="zh-CN" ;;
          en|en-US|en_US) UI_LANG="en" ;;
          *) fail "Unsupported --ui-language value: ${1:-}" ;;
        esac
        ;;
      --content-language)
        shift
        case "${1:-}" in
          zh|en) CONTENT_LANG="$1" ;;
          *) fail "Unsupported --content-language value: ${1:-}" ;;
        esac
        ;;
      --dir)
        shift
        [[ -n "${1:-}" && "$1" != --* ]] || fail "Missing path for --dir."
        INSTALL_DIR="$1"
        ;;
      --data-dir)
        shift
        [[ -n "${1:-}" && "$1" != --* ]] || fail "Missing path for --data-dir."
        WORKSPACE="$1"
        ;;
      --models)
        shift
        case "${1:-}" in
          standard|light|skip) MODEL_PROFILE="$1" ;;
          *) fail "Unsupported --models value: ${1:-} (expected: standard, light, skip)" ;;
        esac
        ;;
      --tts-en)
        INSTALL_TTS_EN="yes"
        ;;
      --no-tts-en)
        INSTALL_TTS_EN="no"
        ;;
      --skip-ollama)
        SKIP_OLLAMA=1
        ;;
      --link-global)
        LINK_GLOBAL="yes"
        ;;
      -y|--yes)
        NON_INTERACTIVE=1
        ;;
      --dry-run)
        DRY_RUN=1
        ;;
      -h|--help)
        usage
        exit 0
        ;;
      *)
        fail "Unknown option: $1 (use --help for usage)"
        ;;
    esac
    shift
  done
}

detect_default_lang() {
  if [[ -n "$UI_LANG" ]]; then
    return
  fi
  local locale="${REACHREEL_LANG:-${LC_ALL:-${LANG:-en}}}"
  case "$locale" in
    zh*|ZH*|Zh*) UI_LANG="zh-CN" ;;
    *) UI_LANG="en" ;;
  esac
}

# ---------- main steps ----------

main() {
  parse_args "$@"
  local explicit_ui_language="$UI_LANG"
  detect_default_lang
  print_banner

  if (( DRY_RUN )); then
    warn "$(msg 'DRY-RUN MODE: no packages, models, or files will be modified.' '预览模式（--dry-run）：不会实际安装软件、下载模型或修改文件。')"
  fi

  # ---- Step 1: Hardware & OS check ----
  step_header "Checking macOS & hardware" "检查系统与硬件环境"

  local os_name arch_name ram_bytes ram_gb chip_name
  os_name="$(uname -s)"
  arch_name="$(uname -m)"
  if [[ "$os_name" != "Darwin" || "$arch_name" != "arm64" ]]; then
    fail "$(msg \
      "ReachReel requires macOS on Apple Silicon (M1/M2/M3/M4). Detected: ${os_name}/${arch_name}." \
      "ReachReel 目前仅支持 Apple Silicon Mac（M1/M2/M3/M4）。当前环境：${os_name}/${arch_name}。")"
  fi
  local macos_version macos_major
  macos_version="$(sw_vers -productVersion 2>/dev/null || echo 0)"
  macos_major="${macos_version%%.*}"
  if [[ "$macos_major" =~ ^[0-9]+$ ]] && (( macos_major < 14 )); then
    fail "$(msg \
      "Local models need macOS 14 (Sonoma) or newer. Detected macOS ${macos_version}." \
      "本地模型需要 macOS 14（Sonoma）或更高版本。当前系统：macOS ${macos_version}。")"
  fi
  ram_bytes="$(sysctl -n hw.memsize 2>/dev/null || echo 0)"
  ram_gb=$(( ram_bytes / 1024 / 1024 / 1024 ))
  chip_name="$(sysctl -n machdep.cpu.brand_string 2>/dev/null || echo 'Apple Silicon')"
  ok "$(msg "Detected: ${chip_name}, ${ram_gb} GB RAM (macOS arm64)" "检测到：${chip_name}，${ram_gb} GB 内存（macOS arm64）")"

  local rec_profile="standard"
  if (( ram_gb > 0 && ram_gb < 28 )); then
    rec_profile="light"
    info "$(msg \
      "Recommended for ${ram_gb} GB RAM: light model pack (qwen3-vl:4b-instruct + qwen3.5:9b, vision_workers=1)" \
      "针对 ${ram_gb} GB 内存推荐：轻量模型档（qwen3-vl:4b-instruct + qwen3.5:9b，vlm_workers=1）")"
  else
    info "$(msg \
      "Recommended for ${ram_gb} GB RAM: standard model pack (qwen3-vl:8b-instruct + qwen3:30b-instruct, vision_workers=2)" \
      "针对 ${ram_gb} GB 内存推荐：标准模型档（qwen3-vl:8b-instruct + qwen3:30b-instruct，vlm_workers=2）")"
  fi

  # ---- Step 2: Interactive preferences ----
  step_header "Configuring installation options" "配置安装选项"

  if [[ -z "$explicit_ui_language" ]] && can_prompt; then
    local lang_ans
    lang_ans="$(prompt_choice "$(msg 'Interface language (1=English, 2=简体中文)' '界面语言（1=English, 2=简体中文）')" "$(is_zh && echo '2' || echo '1')")"
    if [[ "$lang_ans" == "2" || "$lang_ans" == "zh" || "$lang_ans" == "zh-CN" ]]; then
      UI_LANG="zh-CN"
    else
      UI_LANG="en"
    fi
  fi

  if [[ -z "$CONTENT_LANG" ]]; then
    local default_cl="zh"
    is_zh || default_cl="en"
    if can_prompt; then
      local cl_ans
      cl_ans="$(prompt_choice "$(msg 'Default narration language (zh / en)' '默认成片旁白语言（zh / en）')" "$default_cl")"
      case "$cl_ans" in
        en|EN) CONTENT_LANG="en" ;;
        *) CONTENT_LANG="zh" ;;
      esac
    else
      CONTENT_LANG="$default_cl"
    fi
  fi

  if [[ -z "$MODEL_PROFILE" ]]; then
    if (( SKIP_OLLAMA )); then
      MODEL_PROFILE="skip"
    elif can_prompt; then
      info "$(msg \
        'Ollama model packs: [1] standard (qwen3-vl:8b + qwen3:30b, ~24GB)  [2] light (qwen3-vl:4b + qwen3.5:9b, ~9GB)  [3] skip' \
        'Ollama 模型档位：[1] standard 标准档（qwen3-vl:8b + qwen3:30b，约24GB）  [2] light 轻量档（qwen3-vl:4b + qwen3.5:9b，约9GB）  [3] skip 稍后手动下载')"
      local def_m="1"
      [[ "$rec_profile" == "light" ]] && def_m="2"
      local m_ans
      m_ans="$(prompt_choice "$(msg 'Select model pack (1/2/3)' '选择模型档位（1/2/3）')" "$def_m")"
      case "$m_ans" in
        1|standard) MODEL_PROFILE="standard" ;;
        2|light) MODEL_PROFILE="light" ;;
        *) MODEL_PROFILE="skip" ;;
      esac
    else
      MODEL_PROFILE="$rec_profile"
    fi
  fi

  if [[ -z "$INSTALL_TTS_EN" ]]; then
    local def_en="n"
    [[ "$CONTENT_LANG" == "en" ]] && def_en="y"
    if prompt_yes_no "$(msg 'Install optional English Kokoro voiceover pack (tts-en + spaCy)?' '是否同时安装英文配音扩展包（tts-en + spaCy）？')" "$def_en"; then
      INSTALL_TTS_EN="yes"
    else
      INSTALL_TTS_EN="no"
    fi
  fi

  if [[ -z "$LINK_GLOBAL" ]]; then
    if prompt_yes_no "$(msg 'Link `reachreel` into ~/.local/bin so it can be run from any folder?' '是否将 `reachreel` 软链接到 ~/.local/bin 以便全局直接调用？')" "y"; then
      LINK_GLOBAL="yes"
    else
      LINK_GLOBAL="no"
    fi
  fi

  local vlm_model llm_model
  local vision_workers=2
  if [[ "$MODEL_PROFILE" == "light" ]]; then
    vision_workers=1
    vlm_model="qwen3-vl:4b-instruct"
    llm_model="qwen3.5:9b"
  else
    vlm_model="qwen3-vl:8b-instruct"
    llm_model="qwen3:30b-instruct"
  fi
  ok "$(msg \
    "Plan: ui=${UI_LANG}, content=${CONTENT_LANG}, models=${MODEL_PROFILE} (${vlm_model} / ${llm_model}), tts-en=${INSTALL_TTS_EN}" \
    "配置确认：界面=${UI_LANG}，成片=${CONTENT_LANG}，模型=${MODEL_PROFILE}（${vlm_model} / ${llm_model}），英文配音=${INSTALL_TTS_EN}")"

  # ---- Step 3: Choose the package environment ----
  step_header "Locating the ReachReel installation" "准备 ReachReel 安装目录"

  if [[ "$INSTALL_DIR" != /* ]]; then
    INSTALL_DIR="$(pwd -P)/${INSTALL_DIR}"
  fi
  if [[ -d "$INSTALL_DIR" ]]; then
    INSTALL_DIR="$(cd -- "$INSTALL_DIR" && pwd -P)"
  fi
  local venv="${INSTALL_DIR}/.venv"
  local venv_python="${venv}/bin/python"
  local reachreel_bin="${venv}/bin/reachreel"
  local managed_marker="${venv}/.reachreel-pypi"
  if [[ -L "$venv" || -e "$venv" ]]; then
    if [[ -L "$venv" || ! -x "$venv_python" || ! -f "$managed_marker" ]]; then
      fail "$(msg "Existing environment at ${venv} is not managed by this installer. Choose a different --dir." "现有环境 ${venv} 并非由此安装器管理。请使用 --dir 选择其他目录。")"
    fi
    if (( ! DRY_RUN )); then
      # A user may have installed a checkout into the managed environment since setup.
      if ! "$venv_python" -I -c '
from importlib.metadata import PackageNotFoundError, distribution

try:
    package = distribution("reachreel")
except PackageNotFoundError:
    pass
else:
    if package.read_text("direct_url.json") is not None:
        raise SystemExit(1)
'; then
        fail "$(msg "Existing ReachReel at ${venv} cannot be reused as a PyPI installation. Choose a different --dir." "无法将 ${venv} 中现有的 ReachReel 用作 PyPI 安装。请使用 --dir 选择其他目录。")"
      fi
    fi
  fi
  ok "$(msg "Package environment: ${venv}" "软件虚拟环境：${venv}")"

  # ---- Step 4: FFmpeg (with libass) ----
  step_header "Preparing FFmpeg (with libass)" "准备 FFmpeg（含 libass 字幕引擎）"

  ensure_ffmpeg

  # ---- Step 5: Python 3.12 venv & ReachReel ----
  step_header "Setting up Python 3.12 environment & ReachReel" "配置 Python 3.12 虚拟环境并安装 ReachReel"

  ensure_uv

  if [[ ! -d "$venv" ]]; then
    run_with_spinner "$(msg 'Creating a Python 3.12 virtual environment with uv' '正在使用 uv 创建 Python 3.12 虚拟环境')" \
      uv venv --python 3.12 "$venv"
    if (( ! DRY_RUN )); then
      touch "$managed_marker"
    fi
  else
    ok "$(msg 'Reusing the managed ReachReel environment' '复用由安装器管理的 ReachReel 虚拟环境')"
  fi

  local pkg_spec="reachreel"
  [[ "$INSTALL_TTS_EN" == "yes" ]] && pkg_spec="reachreel[tts-en]"
  local install_label
  install_label="$(msg "Installing ${pkg_spec} from PyPI" "正在从 PyPI 安装 ${pkg_spec}")"
  run_with_spinner "$install_label" \
    uv --no-config pip install --python "$venv_python" --index-url https://pypi.org/simple --upgrade-package reachreel "$pkg_spec"

  if [[ "$INSTALL_TTS_EN" == "yes" ]]; then
    if (( ! DRY_RUN )) && "$venv_python" -I -c "import spacy; spacy.load('en_core_web_sm')" 2>/dev/null; then
      ok "$(msg 'spaCy model en_core_web_sm already installed' 'spaCy 英文模型 en_core_web_sm 已安装')"
    else
      run_with_spinner "$(msg 'Downloading spaCy English tagger (en_core_web_sm)' '正在下载 spaCy 英文词性模型（en_core_web_sm）')" \
        "$venv_python" -I -m spacy download en_core_web_sm
    fi
  fi

  # ---- Step 6: Ollama & local models ----
  step_header "Configuring Ollama & local VLM/LLM models" "配置 Ollama 与本地视觉/写稿模型"

  if (( SKIP_OLLAMA )); then
    warn "$(msg 'Skipping Ollama setup (--skip-ollama).' '已跳过 Ollama 配置（--skip-ollama）。')"
  else
    if ! ensure_ollama; then
      info "$(msg 'Local analysis is unavailable until Ollama is installed.' '在安装 Ollama 之前，本地分析不可用。')"
    fi

    if (( DRY_RUN )) || command -v ollama >/dev/null 2>&1; then
      if (( DRY_RUN )); then
        info "[dry-run] Start Ollama (the app starts itself after installation; otherwise ollama serve)"
      elif ! curl -fsS http://127.0.0.1:11434/api/tags >/dev/null 2>&1; then
        info "$(msg 'Starting the Ollama service...' '正在启动 Ollama 本地服务...')"
        local registered=0
        if command -v brew >/dev/null 2>&1 && brew services start ollama >/dev/null 2>&1; then
          registered=1
          ok "$(msg \
            'Ollama registered as a background service; it starts again after a reboot.' \
            'Ollama 已注册为后台服务，重启电脑后会自动运行。')"
        elif [[ -d "/Applications/Ollama.app" ]] && open -a Ollama --args hidden >/dev/null 2>&1; then
          registered=1
          ok "$(msg \
            'Started the Ollama app; it runs in the menu bar and starts again after you log in.' \
            '已启动 Ollama 应用；它会常驻菜单栏，登录后自动运行。')"
        fi
        if (( registered == 0 )); then
          nohup ollama serve >/tmp/reachreel-ollama.log 2>&1 &
          info "$(msg \
            'Started Ollama for this session only. Open the Ollama app to keep it running after a restart.' \
            '已临时启动 Ollama，本次可用；如需重启后自动运行，请打开 Ollama 应用。')"
        fi
        local waited=0
        while ! curl -fsS http://127.0.0.1:11434/api/tags >/dev/null 2>&1; do
          sleep 1
          waited=$(( waited + 1 ))
          if (( waited >= 30 )); then
            warn "$(msg \
              'Ollama did not respond within 30s. Run `ollama serve` in another Terminal, then run this installer again.' \
              'Ollama 30 秒内未响应。请在另一个终端运行 `ollama serve`，然后重新运行安装器。')"
            break
          fi
        done
      fi

      if [[ "$MODEL_PROFILE" == "skip" ]]; then
        info "$(msg 'Model download skipped. Pull models later with `ollama pull`.' '已跳过模型下载，后续可用 `ollama pull` 手动拉取。')"
      elif (( DRY_RUN )); then
        info "[dry-run] ollama pull ${vlm_model}"
        info "[dry-run] ollama pull ${llm_model}"
      elif curl -fsS http://127.0.0.1:11434/api/tags >/dev/null 2>&1; then
        local installed_models
        installed_models="$(ollama list 2>/dev/null | awk '{print $1}' || true)"
        local model
        local missing_models=()
        for model in "$vlm_model" "$llm_model"; do
          if printf "%s\n" "$installed_models" | grep -Fx "$model" >/dev/null 2>&1; then
            ok "$(msg "Model already present: ${model}" "模型已存在：${model}")"
          else
            local need free
            need="$(model_size_gb "$model")"
            free="$(available_gb "$HOME")"
            if (( need + 2 > free )); then
              warn "$(msg \
                "Not enough disk space for ${model}: about ${need} GB needed, ${free} GB available." \
                "磁盘空间不足以安装 ${model}：需要约 ${need} GB，当前可用 ${free} GB。")"
              missing_models+=("$model")
              continue
            fi
            info "$(msg "Pulling model ${model} (streaming live download progress)..." "正在下载模型 ${model}（下方显示实时进度）...")"
            if pull_ollama_model "$model"; then
              ok "$(msg "Model ready: ${model}" "模型下载完成：${model}")"
            else
              missing_models+=("$model")
            fi
          fi
        done
        if (( ${#missing_models[@]} )); then
          warn "$(msg \
            "Some models were not installed. Retry later with:" \
            "部分模型未能安装。之后可手动重试：")"
          for model in "${missing_models[@]}"; do
            warn "  ollama pull ${model}"
          done
        fi
      fi
    fi
  fi

  # ---- Step 7: Initialize workspace & run doctor ----
  step_header "Initializing config, folders & running doctor" "初始化配置文件、素材目录并执行环境自检"

  local config_file data_dir
  if (( DRY_RUN )); then
    # The installer only runs on macOS. Preview without importing an uninstalled package.
    config_file="$HOME/Library/Application Support/reachreel/config.toml"
    data_dir="$HOME/reach-workspace/reachreel"
  else
    config_file="$("$venv_python" -I -c 'from reachreel.core.paths import config_path; print(config_path())')"
    data_dir="$("$venv_python" -I -c 'from reachreel.core.paths import data_root; print(data_root())')"
  fi

  if [[ -e "$config_file" || -L "$config_file" ]]; then
    info "$(msg "Keeping existing ${config_file} untouched." "检测到已有 ${config_file}，已保留原配置未覆盖。")"
    if [[ -n "$WORKSPACE" ]]; then
      warn "$(msg 'To change an existing data directory, use reachreel config set data_root DIR.' '要更改现有数据目录，请使用 reachreel config set data_root DIR。')"
    fi
  else
    if [[ -n "$WORKSPACE" ]]; then
      data_dir="$WORKSPACE"
    elif can_prompt; then
      data_dir="$(prompt_choice "$(msg 'Folder for background music, jobs and finished videos' '存放背景音乐、任务和成片的目录')" "$data_dir")"
    fi
    if (( DRY_RUN )); then
      info "[dry-run] Write ${config_file} (if absent)"
      info "[dry-run] Create ${data_dir}/inputs/bgm and ${data_dir}/output"
    else
      # Use the same settings template as config init, with the choices made above.
      "$venv_python" -I - "$data_dir" "$UI_LANG" "$CONTENT_LANG" "$vlm_model" "$llm_model" "$vision_workers" <<'PYTHON'
from os import link
from pathlib import Path
from sys import argv
from tempfile import NamedTemporaryFile

from reachreel.core.config import starter_config
from reachreel.core.paths import config_path

root, ui, content, vision, llm, workers = argv[1:]
root = Path(root).expanduser().resolve()
config = config_path()
config.parent.mkdir(parents=True, exist_ok=True)
with NamedTemporaryFile(mode="w", encoding="utf-8", dir=config.parent) as temp:
    temp.write(starter_config(
        data_root=str(root),
        ui_language=ui,
        content_language=content,
        vision_model=vision,
        llm_model=llm,
        vision_workers=int(workers),
    ))
    temp.flush()
    try:
        link(temp.name, config)
    except FileExistsError:
        pass
PYTHON
    fi
  fi

  local global_bin="$HOME/.local/bin/reachreel"
  if [[ "$LINK_GLOBAL" == "yes" ]]; then
    if [[ -L "$global_bin" && "$global_bin" -ef "$reachreel_bin" ]]; then
      ok "$(msg "Command already linked: ${global_bin}" "命令链接已存在：${global_bin}")"
    elif [[ -e "$global_bin" || -L "$global_bin" ]]; then
      warn "$(msg \
        "Typing 'reachreel' still runs the existing command at ${global_bin}. Run ${reachreel_bin} to use this installation." \
        "在终端输入 'reachreel' 仍会运行 ${global_bin} 中的旧命令。要使用本次安装，请运行 ${reachreel_bin}。")"
    else
      run_with_spinner "$(msg 'Preparing ~/.local/bin' '正在准备 ~/.local/bin')" mkdir -p "${global_bin%/*}"
      run_with_spinner "$(msg 'Linking the reachreel command' '正在链接 reachreel 命令')" ln -s "$reachreel_bin" "$global_bin"
    fi
  fi

  local cmd_prefix
  printf -v cmd_prefix '%q' "$reachreel_bin"
  if (( DRY_RUN )); then
    info "[dry-run] ${cmd_prefix} --ui-language ${UI_LANG} doctor"
  else
    data_dir="$("$venv_python" -I -c 'from reachreel.core.config import Settings; from reachreel.core.paths import config_path; print(Settings.load(config_path()).data_root)')"
    mkdir -p "${data_dir}/inputs/bgm" "${data_dir}/output"
    ok "$(msg "Settings: ${config_file}" "配置文件：${config_file}")"
    ok "$(msg "Media folder ready: ${data_dir} (BGM in inputs/bgm/, finished videos in output/)" "素材目录已就绪：${data_dir}（BGM 放 inputs/bgm/，成片在 output/）")"

    printf "\n"
    if "$venv_python" -I "$reachreel_bin" --ui-language "$UI_LANG" doctor; then
      ok "$(msg 'All checks passed! ReachReel is ready.' '全部环境自检通过！ReachReel 已准备就绪。')"
    else
      warn "$(msg 'Doctor reported items needing attention above.' '环境自检仍有需要处理的项，请参考上方提示。')"
    fi

    if [[ "$(command -v reachreel 2>/dev/null || true)" == "$global_bin" && -L "$global_bin" && "$global_bin" -ef "$reachreel_bin" ]]; then
      cmd_prefix="reachreel"
    fi
  fi

  printf "\n"
  printf "  %s%s%s\n" "${C_BOLD}" "$(msg 'Next steps:' '快速上手：')" "${C_RESET}"
  printf "    1. %s\n" "$(msg 'Make your first video. Replace the example path with your own.' '制作第一条视频。把命令里的示例路径换成你的原片路径。')"
  printf '       %s%s make "$HOME/Movies/Trip.mp4"%s\n' "${C_CYAN}" "${cmd_prefix}" "${C_RESET}"
  printf "    2. %s\n" "$(msg 'Open the finished video using the path printed at the end.' '运行结束后，按终端打印的路径打开成片。')"
  printf "    3. %s\n" "$(msg 'To review the narration first, add --review-script. See README.md for the full steps.' '想先审旁白时，加上 --review-script。具体步骤见 README.zh-CN.md。')"
}

main "$@"
