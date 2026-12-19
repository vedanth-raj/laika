// Pluto's launcher for the Microsoft Store package. A Store app must start a real program, and it can't pass arguments
// to one, so this tiny program starts Python with the right file. It is the Windows twin of mac_app/launcher.c.
//
// Beside itself it reads "<its own name>.run", lines of plain text, all paths relative to its own folder:
//     line 1: the Python to use      python\pythonw.exe
//     line 2: the file to run        app\run.py
//     line 3+: one argument a line   --supervise
// So Pluto.exe and "Pluto Control.exe" are the same program with a different .run file next to them.
//
// Built on Windows:  gcc -O2 -municode -mwindows -o Pluto.exe launcher.c
#include <windows.h>
#include <stdio.h>
#include <stdlib.h>
#include <wchar.h>

#define LINES 32

// Everything before the last backslash of `path`, in place ("C:\a\b.exe" -> "C:\a").
static void folder_of(wchar_t *path) {
    wchar_t *cut = wcsrchr(path, L'\\');
    if (cut) *cut = 0;
}

// One argument for a command line: quoted, with backslashes before a quote doubled, as Windows reads them back.
static void add_quoted(wchar_t *out, size_t room, const wchar_t *arg) {
    size_t n = wcslen(out);
    if (n + 3 >= room) return;
    out[n++] = L'"';
    for (const wchar_t *p = arg; *p && n + 3 < room; p++) {
        if (*p == L'"') {
            size_t slashes = 0;
            while (n > 0 && out[n - 1] == L'\\') { slashes++; n--; }
            for (size_t i = 0; i < slashes * 2 + 1 && n + 3 < room; i++) out[n++] = L'\\';
        }
        out[n++] = *p;
    }
    out[n++] = L'"';
    out[n++] = L' ';
    out[n] = 0;
}

int wmain(int argc, wchar_t **argv) {
    wchar_t self[MAX_PATH], base[MAX_PATH], list[MAX_PATH];
    if (!GetModuleFileNameW(NULL, self, MAX_PATH)) return 1;
    wcscpy(base, self);
    folder_of(base);

    // "...\Pluto.exe" -> "...\Pluto.run"
    wcscpy(list, self);
    wchar_t *dot = wcsrchr(list, L'.');
    if (!dot || wcschr(dot, L'\\')) return 1;
    wcscpy(dot, L".run");

    FILE *f = _wfopen(list, L"rt, ccs=UTF-8");
    if (!f) { MessageBoxW(NULL, L"Pluto's start-up file is missing. Please install Pluto again.", L"Pluto", MB_ICONERROR); return 1; }
    wchar_t lines[LINES][MAX_PATH];
    int count = 0;
    while (count < LINES && fgetws(lines[count], MAX_PATH, f)) {
        size_t n = wcslen(lines[count]);
        while (n && (lines[count][n - 1] == L'\n' || lines[count][n - 1] == L'\r' || lines[count][n - 1] == L' ')) lines[count][--n] = 0;
        if (n) count++;
    }
    fclose(f);
    if (count < 2) { MessageBoxW(NULL, L"Pluto's start-up file is damaged. Please install Pluto again.", L"Pluto", MB_ICONERROR); return 1; }

    wchar_t python[MAX_PATH * 2], script[MAX_PATH * 2];
    _snwprintf(python, MAX_PATH * 2, L"%ls\\%ls", base, lines[0]);
    _snwprintf(script, MAX_PATH * 2, L"%ls\\%ls", base, lines[1]);
    if (GetFileAttributesW(python) == INVALID_FILE_ATTRIBUTES) {
        MessageBoxW(NULL, L"Pluto can't find its Python. Please install Pluto again.", L"Pluto", MB_ICONERROR);
        return 1;
    }

    // python\pythonw.exe  app\run.py  <lines 3 and after>  <anything the user passed>
    static wchar_t cmd[32768];
    cmd[0] = 0;
    add_quoted(cmd, 32768, python);
    add_quoted(cmd, 32768, script);
    for (int i = 2; i < count; i++) add_quoted(cmd, 32768, lines[i]);
    for (int i = 1; i < argc; i++) add_quoted(cmd, 32768, argv[i]);

    STARTUPINFOW si = {0};
    PROCESS_INFORMATION pi = {0};
    si.cb = sizeof si;
    // Pluto's own folder is the working folder, so its settings, cache and log land where they always do.
    wchar_t here[MAX_PATH * 2];
    _snwprintf(here, MAX_PATH * 2, L"%ls\\app", base);
    if (!CreateProcessW(python, cmd, NULL, NULL, FALSE, CREATE_NO_WINDOW, NULL, here, &si, &pi)) {
        MessageBoxW(NULL, L"Pluto didn't start. Please install Pluto again.", L"Pluto", MB_ICONERROR);
        return 1;
    }
    // Stay until Pluto ends, so Windows shows it as running and can close it with the app.
    WaitForSingleObject(pi.hProcess, INFINITE);
    DWORD code = 1;
    GetExitCodeProcess(pi.hProcess, &code);
    CloseHandle(pi.hThread);
    CloseHandle(pi.hProcess);
    return (int)code;
}
