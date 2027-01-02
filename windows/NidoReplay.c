/* NidoReplay.exe : démarre l'application avec le Python livré à côté.
 *
 * Avec « -m module », il se comporte comme python.exe : c'est ainsi que l'app lance yt-dlp et sa mise à jour.
 *
 * Le programme construit est gardé dans le dépôt et repris tel quel à chaque version : un fichier qui change
 * redevient inconnu des antivirus. Il ne contient donc ni la version de l'app, ni celle de Python. */
#include <windows.h>
#include <stdlib.h>
#include <wchar.h>

typedef int (*py_main)(int, wchar_t **);
typedef int (*set_env)(const wchar_t *, const wchar_t *);

static void put(const wchar_t *name, const wchar_t *value)
{
    set_env ucrt = (set_env)(void *)GetProcAddress(LoadLibraryW(L"ucrtbase.dll"), "_wputenv_s");
    SetEnvironmentVariableW(name, value);
    if (ucrt) ucrt(name, value);
}

static int stop(const wchar_t *text)
{
    MessageBoxW(NULL, text, L"NidoReplay", MB_ICONERROR);
    return 1;
}

/* Ajoute à « folder » le nom de la bibliothèque Python, python313.dll par exemple (python3.dll n'est qu'un relais). */
static void find_python(wchar_t *folder)
{
    size_t end = wcslen(folder);
    WIN32_FIND_DATAW found;
    wcscat(folder, L"python3*.dll");
    HANDLE search = FindFirstFileW(folder, &found);
    folder[end] = 0;
    if (search == INVALID_HANDLE_VALUE) return;
    do {
        if (wcslen(found.cFileName) == 13) wcscpy(folder + end, found.cFileName);
    } while (FindNextFileW(search, &found));
    FindClose(search);
}

int WINAPI wWinMain(HINSTANCE a, HINSTANCE b, PWSTR c, int d)
{
    static wchar_t exe[32768], lib[32768], script[32768];
    (void)a; (void)b; (void)c; (void)d;
    if (!GetModuleFileNameW(NULL, exe, 32000)) return 1;
    wcscpy(lib, exe);
    *(wcsrchr(lib, L'\\') + 1) = 0;
    wcscpy(script, lib);
    wcscat(script, L"code\\windows\\lanceur.py");

    find_python(lib);

    int tool = __argc > 1 && !wcscmp(__wargv[1], L"-m");
    /* Un autre Python installé sur la machine ne doit rien changer à celui-ci. */
    put(L"PYTHONHOME", L"");
    put(L"PYTHONNOUSERSITE", L"1");
    put(L"PYTHONDONTWRITEBYTECODE", L"1");
    put(L"PYTHONUTF8", L"1");
    if (!tool) put(L"PYTHONPATH", L"");

    HMODULE python = LoadLibraryW(lib);
    py_main run = python ? (py_main)(void *)GetProcAddress(python, "Py_Main") : NULL;
    if (!run) return stop(L"Fichiers manquants : r\u00e9installez NidoReplay.\nMissing files: please reinstall NidoReplay.");

    wchar_t **args = calloc(__argc + 2, sizeof *args);
    int n = 0;
    args[n++] = exe;
    if (!tool) args[n++] = script;
    for (int i = 1; i < __argc; i++) args[n++] = __wargv[i];
    return run(n, args);
}
