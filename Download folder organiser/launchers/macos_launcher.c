/* Universal macOS 11.0+ (arm64 + x86_64) Mach-O launcher for DropSort.app. */

#include <errno.h>
#include <libgen.h>
#include <limits.h>
#include <mach-o/dyld.h>
#include <spawn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <unistd.h>

extern char **environ;

static int run_command_wait(const char *exe, char *const argv[]) {
    pid_t pid = 0;
    int status = 0;
    if (posix_spawn(&pid, exe, NULL, NULL, argv, environ) != 0) {
        return -1;
    }
    while (waitpid(pid, &status, 0) == -1) {
        if (errno != EINTR) {
            return -1;
        }
    }
    if (WIFEXITED(status)) {
        return WEXITSTATUS(status);
    }
    return -1;
}

static void show_alert(const char *message) {
    char script[2048];
    snprintf(
        script,
        sizeof(script),
        "display dialog \"%s\" buttons {\"OK\"} default button \"OK\" with icon stop with title \"DropSort\"",
        message
    );
    char *argv[] = {"/usr/bin/osascript", "-e", script, NULL};
    run_command_wait("/usr/bin/osascript", argv);
}

static void extend_path_env(void) {
    const char *old_path = getenv("PATH");
    if (!old_path) {
        old_path = "/usr/bin:/bin:/usr/sbin:/sbin";
    }
    const char *extra =
        "/opt/homebrew/bin:/usr/local/bin:"
        "/Library/Frameworks/Python.framework/Versions/Current/bin:"
        "/Library/Frameworks/Python.framework/Versions/3.12/bin:"
        "/Library/Frameworks/Python.framework/Versions/3.11/bin:"
        "/Library/Frameworks/Python.framework/Versions/3.10/bin:"
        "/Library/Frameworks/Python.framework/Versions/3.9/bin";
    size_t len = strlen(extra) + 1 + strlen(old_path) + 1;
    char *new_path = (char *)malloc(len);
    if (!new_path) {
        return;
    }
    snprintf(new_path, len, "%s:%s", extra, old_path);
    setenv("PATH", new_path, 1);
    free(new_path);
}

static int venv_is_healthy(const char *venv_py) {
    if (access(venv_py, X_OK) != 0) {
        return 0;
    }
    char *check_argv[] = {
        (char *)venv_py,
        "-c",
        "import sys, PySide6, watchdog, pypdf, PIL; raise SystemExit(0 if sys.version_info >= (3, 9) else 1)",
        NULL
    };
    return run_command_wait(venv_py, check_argv) == 0;
}

int main(int argc, char *argv[]) {
    char raw_exe[PATH_MAX];
    uint32_t size = sizeof(raw_exe);
    if (_NSGetExecutablePath(raw_exe, &size) != 0) {
        show_alert("Unable to resolve DropSort application path.");
        return 1;
    }

    char resolved_exe[PATH_MAX];
    if (!realpath(raw_exe, resolved_exe)) {
        snprintf(resolved_exe, sizeof(resolved_exe), "%s", raw_exe);
    }

    /* .../projectDir/DropSort.app/Contents/MacOS/DropSort -> go up 4 levels */
    char work[PATH_MAX];
    snprintf(work, sizeof(work), "%s", resolved_exe);
    for (int i = 0; i < 4; i++) {
        char *parent = dirname(work);
        if (!parent) {
            show_alert("Invalid DropSort bundle directory layout.");
            return 1;
        }
        memmove(work, parent, strlen(parent) + 1);
    }

    char project_dir[PATH_MAX];
    snprintf(project_dir, sizeof(project_dir), "%s", work);

    if (chdir(project_dir) != 0) {
        show_alert("Could not switch into the DropSort folder.");
        return 1;
    }

    extend_path_env();
    setenv("PYTHONPATH", project_dir, 1);
    setenv("PYTHONUNBUFFERED", "1", 1);

    char venv_py[PATH_MAX];
    snprintf(venv_py, sizeof(venv_py), "%s/.venv/bin/python3", project_dir);

    if (!venv_is_healthy(venv_py)) {
        char setup_cmd[PATH_MAX];
        snprintf(setup_cmd, sizeof(setup_cmd), "%s/Launch DropSort.command", project_dir);
        chmod(setup_cmd, 0755);

        char *setup_argv[] = {
            "/bin/bash",
            setup_cmd,
            "--setup-only",
            "--non-interactive",
            NULL
        };
        int rc = run_command_wait("/bin/bash", setup_argv);
        if (rc == 2) {
            /* No usable Python 3.9+ found yet: open Terminal guided setup so user can install Python cleanly. */
            char *term_argv[] = {"/usr/bin/open", "-a", "Terminal", setup_cmd, NULL};
            run_command_wait("/usr/bin/open", term_argv);
            return 0;
        }
        if (rc != 0 || !venv_is_healthy(venv_py)) {
            show_alert("First-time DropSort setup failed. Double-click 'Launch DropSort.command' in the DropSort folder or check /tmp/dropsort_setup.log for details.");
            return 1;
        }
    }

    int extra = 0;
    for (int i = 1; i < argc; i++) {
        if (strncmp(argv[i], "-psn_", 5) != 0) {
            extra++;
        }
    }

    char **exec_args = (char **)calloc((size_t)(extra + 4), sizeof(char *));
    if (!exec_args) {
        return 1;
    }

    int idx = 0;
    exec_args[idx++] = venv_py;
    exec_args[idx++] = "-m";
    exec_args[idx++] = "dropsort";
    for (int i = 1; i < argc; i++) {
        if (strncmp(argv[i], "-psn_", 5) != 0) {
            exec_args[idx++] = argv[i];
        }
    }
    exec_args[idx] = NULL;

    execv(venv_py, exec_args);

    char err_msg[512];
    snprintf(
        err_msg,
        sizeof(err_msg),
        "Failed to launch DropSort (%s). Double-click 'Launch DropSort.command' to repair.",
        strerror(errno)
    );
    show_alert(err_msg);
    free(exec_args);
    return 1;
}
