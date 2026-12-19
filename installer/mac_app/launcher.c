// Pluto's launcher on a Mac. A real program (not a script), so that macOS asks its questions in Pluto's own name and remembers the
// answers. It starts what ../Resources/run says (line 1: the folder, line 2: the program, then one argument a line), writes what
// that prints to ~/Library/Logs/Pluto.log, and stays until it ends.
// Built on a Mac: clang -O2 -arch arm64 -arch x86_64 -mmacosx-version-min=11.0 -o launcher launcher.c
#include <errno.h>
#include <fcntl.h>
#include <libgen.h>
#include <limits.h>
#include <mach-o/dyld.h>
#include <signal.h>
#include <spawn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/wait.h>
#include <unistd.h>

extern char **environ;
static volatile pid_t child = 0;
static void pass_on(int sig) { if (child > 0) kill(child, sig); }

int main(void) {
    char self[PATH_MAX], real[PATH_MAX], path[PATH_MAX + 32], text[16384], log[PATH_MAX];
    uint32_t size = sizeof self;
    if (_NSGetExecutablePath(self, &size) || !realpath(self, real)) return 1;
    snprintf(path, sizeof path, "%s/../Resources/run", dirname(real));
    FILE *f = fopen(path, "r");
    if (!f) return 1;
    size_t n = fread(text, 1, sizeof text - 1, f);
    fclose(f);
    text[n] = 0;
    char *words[64];
    int count = 0;
    for (char *line = strtok(text, "\n"); line && count < 63; line = strtok(NULL, "\n")) words[count++] = line;
    words[count] = NULL;
    if (count < 2 || chdir(words[0])) return 1;
    posix_spawn_file_actions_t files;
    posix_spawn_file_actions_init(&files);
    const char *home = getenv("HOME");
    snprintf(log, sizeof log, "%s/Library/Logs/Pluto.log", home ? home : "/tmp");
    posix_spawn_file_actions_addopen(&files, 0, "/dev/null", O_RDONLY, 0);
    posix_spawn_file_actions_addopen(&files, 1, log, O_WRONLY | O_CREAT | O_APPEND, 0600);
    posix_spawn_file_actions_adddup2(&files, 1, 2);
    signal(SIGTERM, pass_on);
    signal(SIGINT, pass_on);
    signal(SIGHUP, pass_on);
    pid_t pid;
    if (posix_spawn(&pid, words[1], &files, NULL, &words[1], environ)) return 1;
    child = pid;
    int status = 0;
    while (waitpid(pid, &status, 0) < 0 && errno == EINTR) {}
    return WIFEXITED(status) ? WEXITSTATUS(status) : 1;
}
