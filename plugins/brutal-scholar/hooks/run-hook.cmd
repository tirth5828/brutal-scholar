: << 'CMDBLOCK'
@echo off
REM Cross-platform wrapper for the plugin's hook scripts. The polyglot pattern
REM (one file that is both a batch file and a shell script) follows the one
REM used by obra/superpowers (MIT licence).
REM
REM On Windows, cmd.exe runs this batch part, which finds bash and calls it.
REM On macOS and Linux, the shell reads the file as a script (":" does nothing).
REM
REM Hook scripts have no extension ("session-start", not "session-start.sh"),
REM so Claude Code on Windows does not put "bash" in front of the command.
REM
REM Usage: run-hook.cmd <script-name> [args...]

if "%~1"=="" (
    echo run-hook.cmd: missing script name >&2
    exit /b 0
)

setlocal
set "HOOK_DIR=%~dp0"
set "BASH_EXE="

REM Git for Windows in its standard places.
if exist "C:\Program Files\Git\bin\bash.exe" set "BASH_EXE=C:\Program Files\Git\bin\bash.exe"
if not defined BASH_EXE if exist "C:\Program Files (x86)\Git\bin\bash.exe" set "BASH_EXE=C:\Program Files (x86)\Git\bin\bash.exe"

REM A per-user Git for Windows. LOCALAPPDATA must be set: without it the path
REM would start at the root of the current drive, where anyone can put a file.
if not defined BASH_EXE if defined LOCALAPPDATA if exist "%LOCALAPPDATA%\Programs\Git\bin\bash.exe" set "BASH_EXE=%LOCALAPPDATA%\Programs\Git\bin\bash.exe"

REM bash on PATH (MSYS2, Cygwin, a Git in another place). where.exe is called
REM by its full path, and with $PATH: so nothing comes from the current folder.
REM The WSL launchers (System32, Sysnative, the Store alias) are skipped: they
REM fail when no Linux distribution is installed.
if not defined BASH_EXE if defined SystemRoot for /f "delims=" %%B in ('"%SystemRoot%\System32\where.exe" $PATH:bash 2^>nul') do if not defined BASH_EXE if not "%%~xB"=="" if /i not "%%~dpB"=="%SystemRoot%\System32\" if /i not "%%~dpB"=="%SystemRoot%\Sysnative\" if /i not "%%~dpB"=="%LOCALAPPDATA%\Microsoft\WindowsApps\" set "BASH_EXE=%%B"

REM No bash: leave quietly. The plugin still works; only the reminder is lost.
if not defined BASH_EXE exit /b 0

"%BASH_EXE%" "%HOOK_DIR%%~1" %2 %3 %4 %5 %6 %7 %8 %9
exit /b 0
CMDBLOCK

# macOS and Linux: run the named script.
# $0 is split on its last / or \ with no call to dirname, and $BASH (bash's own
# path) is used instead of a PATH lookup, so this works when the hook is started
# with an empty PATH. A hook must never block a session, so every way out is 0.
case "$0" in
  */*|*\\*) SCRIPT_DIR="${0%[/\\]*}" ;;
  *) SCRIPT_DIR="." ;;
esac
SCRIPT_NAME="${1:-}"
[ -n "$SCRIPT_NAME" ] || exit 0
shift

if [ -n "${BASH:-}" ]; then
  shell="$BASH"
elif command -v bash >/dev/null 2>&1; then
  shell="bash"
elif command -v zsh >/dev/null 2>&1; then
  shell="zsh"
else
  exit 0
fi

"$shell" "${SCRIPT_DIR}/${SCRIPT_NAME}" "$@" || true
exit 0
