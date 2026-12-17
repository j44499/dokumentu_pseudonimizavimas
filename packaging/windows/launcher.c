/* The program's launcher (Dokumentų pseudonimizavimas.exe): starts python\pythonw.exe -I -m maskapp beside it, with
   the models' folders set (maskcore/paths.py), and shows a message if that fails. No console window.
   Built by packaging/windows/build.py: cl /utf-8 launcher.c /link /SUBSYSTEM:WINDOWS user32.lib */
#define UNICODE
#define _UNICODE
#include <windows.h>
#include <stdio.h>
#include <wchar.h>

#define TITLE L"Dokumentų pseudonimizavimas"

static int fail(const wchar_t *what)
{
    MessageBoxW(NULL, what, TITLE, MB_ICONERROR | MB_OK);
    return 1;
}

int WINAPI wWinMain(HINSTANCE instance, HINSTANCE previous, PWSTR args, int show)
{
    wchar_t dir[32768], value[32768], exe[32768], cmd[32768];
    DWORD n = GetModuleFileNameW(NULL, dir, 32768);
    wchar_t *slash;
    STARTUPINFOW si = {sizeof si};
    PROCESS_INFORMATION pi;
    (void)instance; (void)previous; (void)args; (void)show;
    if (n == 0 || n >= 32768 || !(slash = wcsrchr(dir, L'\\')))
        return fail(L"Nepavyko nustatyti programos aplanko.");
    *slash = 0;
    swprintf(value, 32768, L"%s\\models", dir);
    SetEnvironmentVariableW(L"MASKCORE_MODELS", value);
    swprintf(value, 32768, L"%s\\models\\masking", dir);
    SetEnvironmentVariableW(L"MASKCORE_MASK_MODEL", value);
    swprintf(value, 32768, L"%s\\python\\python.exe", dir);
    SetEnvironmentVariableW(L"MASKCORE_MASK_PYTHON", value);
    swprintf(exe, 32768, L"%s\\python\\pythonw.exe", dir);
    swprintf(cmd, 32768, L"\"%s\" -I -m maskapp", exe);
    if (!CreateProcessW(exe, cmd, NULL, NULL, FALSE, 0, NULL, dir, &si, &pi))
        return fail(L"Nepavyko paleisti programos: trūksta aplanko python. Išskleiskite visą ZIP failą ir bandykite dar kartą.");
    CloseHandle(pi.hThread);
    CloseHandle(pi.hProcess);
    return 0;
}
