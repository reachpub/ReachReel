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

  # ---- Step 4: Homebrew & ffmpeg-full ----
  step_header "Checking Homebrew & FFmpeg (with libass)" "检查 Homebrew 与 FFmpeg（含 libass 字幕引擎）"

  if [[ -x "/opt/homebrew/bin/brew" ]] && ! command -v brew >/dev/null 2>&1; then
    eval "$(/opt/homebrew/bin/brew shellenv)"
  fi
  if ! command -v brew >/dev/null 2>&1 && (( ! DRY_RUN )); then
    fail "$(msg \
      'Homebrew is required. Install it from https://brew.sh and run the ReachReel installer again' \
      '未检测到 Homebrew。请先访问 https://brew.sh 安装 Homebrew，再运行 ReachReel 安装器')"
  fi
  if command -v brew >/dev/null 2>&1; then
    ok "$(msg "Homebrew found: $(command -v brew)" "已检测到 Homebrew：$(command -v brew)")"
  else
    info "[dry-run] Homebrew required: https://brew.sh"
  fi

  local ffmpeg_full_bin="/opt/homebrew/opt/ffmpeg-full/bin/ffmpeg"
  local ffmpeg_filters=""
  if [[ -x "$ffmpeg_full_bin" ]]; then
    ffmpeg_filters="$("$ffmpeg_full_bin" -hide_banner -filters 2>/dev/null || true)"
  fi
  if [[ -n "$ffmpeg_filters" && "$ffmpeg_filters" == *" subtitles "* ]]; then
    ok "$(msg "ffmpeg-full (libass) ready: ${ffmpeg_full_bin}" "ffmpeg-full（含 libass 硬字幕）已就绪：${ffmpeg_full_bin}")"
  else
    run_with_spinner "$(msg 'Installing ffmpeg-full via Homebrew (this may take a few minutes)' '正在通过 Homebrew 安装 ffmpeg-full（首次编译/下载可能需要几分钟）')" \
      brew install ffmpeg-full
  fi

  # ---- Step 5: Python 3.12 venv & ReachReel ----
  step_header "Setting up Python 3.12 environment & ReachReel" "配置 Python 3.12 虚拟环境并安装 ReachReel"

  local py_bin=""
  local use_uv=0
  if command -v uv >/dev/null 2>&1; then
    use_uv=1
    ok "$(msg "Using uv for fast installation: $(command -v uv)" "检测到 uv，将加速依赖安装：$(command -v uv)")"
  else
    for cand in python3.12 python3.11 /opt/homebrew/bin/python3.12 /opt/homebrew/bin/python3.11; do
      if command -v "$cand" >/dev/null 2>&1; then
        py_bin="$(command -v "$cand")"
        break
      fi
    done
    if [[ -z "$py_bin" ]]; then
      run_with_spinner "$(msg 'Installing Python 3.12 via Homebrew' '正在通过 Homebrew 安装 Python 3.12')" \
        brew install python@3.12
      py_bin="/opt/homebrew/bin/python3.12"
    fi
    ok "$(msg "Python found: ${py_bin}" "已检测到 Python：${py_bin}")"
  fi

  if [[ ! -d "$venv" ]]; then
    if (( use_uv )); then
      run_with_spinner "$(msg 'Creating a Python 3.12 virtual environment with uv' '正在使用 uv 创建 Python 3.12 虚拟环境')" \
        uv venv --python 3.12 "$venv"
    else
      run_with_spinner "$(msg 'Creating a Python virtual environment' '正在创建 Python 虚拟环境')" \
        "$py_bin" -m venv "$venv"
    fi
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
  if (( use_uv )); then
    run_with_spinner "$install_label" \
      uv --no-config pip install --python "$venv_python" --index-url https://pypi.org/simple --upgrade-package reachreel "$pkg_spec"
  else
    # uv creates environments without pip. Bootstrap it when switching to pip.
    if (( DRY_RUN )) || ! "$venv_python" -I -m pip --version >/dev/null 2>&1; then
      run_with_spinner "$(msg 'Preparing pip' '正在准备 pip')" "$venv_python" -I -m ensurepip --upgrade
    fi
    run_with_spinner "$install_label" \
      "$venv_python" -I -m pip --isolated install --index-url https://pypi.org/simple --upgrade "$pkg_spec"
  fi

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
    if ! command -v ollama >/dev/null 2>&1; then
      if prompt_yes_no "$(msg 'Ollama is not installed. Install it via Homebrew now?' '未检测到 Ollama，是否现在通过 Homebrew 安装？')" "y"; then
        run_with_spinner "$(msg 'Installing Ollama via Homebrew' '正在通过 Homebrew 安装 Ollama')" \
          brew install ollama
      else
        warn "$(msg 'Skipping Ollama installation; install it from https://ollama.com later.' '已跳过 Ollama 安装，稍后可前往 https://ollama.com 安装。')"
      fi
    else
      ok "$(msg "Ollama found: $(command -v ollama)" "已检测到 Ollama：$(command -v ollama)")"
    fi

    if (( DRY_RUN )) || command -v ollama >/dev/null 2>&1; then
      if (( DRY_RUN )) || ! curl -fsS http://127.0.0.1:11434/api/tags >/dev/null 2>&1; then
        if (( DRY_RUN )); then
          info "[dry-run] Starting Ollama service (ollama serve)"
        else
          info "$(msg 'Starting Ollama background service...' '正在启动 Ollama 本地服务...')"
          nohup ollama serve >/tmp/reachreel-ollama.log 2>&1 &
          local waited=0
          while ! curl -fsS http://127.0.0.1:11434/api/tags >/dev/null 2>&1; do
            sleep 1
            waited=$(( waited + 1 ))
            if (( waited >= 15 )); then
              warn "$(msg 'Ollama did not respond within 15s; please run `ollama serve` manually.' 'Ollama 15 秒内未响应，请手动运行 `ollama serve`。')"
              break
            fi
          done
        fi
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
        for model in "$vlm_model" "$llm_model"; do
          if printf "%s\n" "$installed_models" | grep -Fx "$model" >/dev/null 2>&1; then
            ok "$(msg "Model already present: ${model}" "模型已存在：${model}")"
          else
            info "$(msg "Pulling model ${model} (streaming live download progress)..." "正在下载模型 ${model}（下方显示实时进度）...")"
            ollama pull "$model"
            ok "$(msg "Model ready: ${model}" "模型下载完成：${model}")"
          fi
        done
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
      warn "$(msg "Keeping the existing command at ${global_bin}. Use ${reachreel_bin} for this installation." "已保留 ${global_bin} 中的现有命令。本次安装请使用 ${reachreel_bin}。")"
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
