/* Hand a native program its prompt from a file instead of from the command line, for a CLI that takes its
 * prompt only as an argument and reads it from nowhere else: jcode, whose `run` takes only <MESSAGE>
 * (runner/server.py, _build_jcode). Built into the image beside the runner (Dockerfile, stage "prompt-argv").
 *
 *     LD_PRELOAD=<this library> HR_PROMPT_FILE=<prompt file> HR_PROMPT_EXE=<the program's own path> \
 *         <program> ... -- {hr:prompt}
 *
 * The dynamic loader runs this library's initializer before the program's own, with the program's argc and argv.
 * In the program named by HR_PROMPT_EXE (matched against /proc/self/exe, so a shell or launcher in between, which
 * holds the same arguments, never takes the text into an exec of its own), the argument equal to PROMPT_ARG is
 * pointed at the file's text. The program then reads the prompt from its arguments as it would have from its
 * command line, while the command line it was started with (what `ps` lists, /proc/<pid>/cmdline, which is the
 * memory the kernel laid out at exec and is not touched here) holds only the placeholder. The file is the
 * session's own, 0600 (server.py, _prompt_handover), and goes as soon as it is read.
 *
 * The file must be the program's own (its owner is the program's effective uid) and private (no access for group
 * or others), checked on the open file itself. The program's own environment loses all these variables here, so
 * nothing it starts loads this library or looks for the prompt. Anything that stops the hand-over in the program
 * stops the program, loudly: a turn never runs with the placeholder as its prompt. Everywhere else this does
 * nothing at all.
 *
 * HR_START_DIR_UNREAD, when set, names files of the program's start folder, relative and joined with ':', that the
 * program itself doesn't read: opening one of them for reading fails with "Permission denied". It is how a program
 * with no switch for its project servers starts the ones set in the harness (jcode, _build_jcode). The files stay as they are, can be written, and whatever the program
 * starts reads them as usual. The variable goes from the environment with the others.
 *
 * libc only. This file ships with the runner; the library is root-owned and read-only, never in a session's tree.
 */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <stdarg.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

#define PROMPT_ARG "{hr:prompt}"

static void say_and_exit(const char *why) {
    static const char head[] = "the prompt could not be handed over: ";
    ssize_t ignored = write(2, head, sizeof head - 1);
    ignored = write(2, why, strlen(why));
    ignored = write(2, "\n", 1);
    (void)ignored;
    _exit(2);
}

static char unread[8][4096];
static int unread_count = 0;

/* 1 when this open is the program reading a file it is kept from: compared as text, because a loader builds the name
 * from the start folder and the file's own name. */
static int kept_from(const char *path, int flags) {
    if (unread_count == 0 || path == NULL || (flags & O_ACCMODE) != O_RDONLY)
        return 0;
    for (int i = 0; i < unread_count; i++)
        if (strcmp(path, unread[i]) == 0)
            return 1;
    return 0;
}

#define OPENER(name)                                                                  \
    int name(const char *path, int flags, ...) {                                      \
        static int (*real)(const char *, int, ...) = NULL;                            \
        if (real == NULL)                                                             \
            real = (int (*)(const char *, int, ...))dlsym(RTLD_NEXT, #name);          \
        if (kept_from(path, flags) || real == NULL) {                                 \
            errno = EACCES;                                                           \
            return -1;                                                                \
        }                                                                             \
        if ((flags & O_CREAT) != 0 || (flags & O_TMPFILE) == O_TMPFILE) {             \
            va_list ap;                                                               \
            va_start(ap, flags);                                                      \
            mode_t mode = va_arg(ap, mode_t);                                         \
            va_end(ap);                                                               \
            return real(path, flags, mode);                                           \
        }                                                                             \
        return real(path, flags);                                                     \
    }
OPENER(open)
OPENER(open64)

static void keep_from(const char *names) {
    char dir[4096];
    if (getcwd(dir, sizeof dir) == NULL)
        say_and_exit("its start folder can't be read");
    size_t dl = strlen(dir);
    while (*names != '\0') {
        size_t nl = strcspn(names, ":");
        if (nl > 0) {
            if (unread_count == (int)(sizeof unread / sizeof unread[0]) || dl + 1 + nl >= sizeof unread[0])
                say_and_exit("too many files to keep from it");
            char *to = unread[unread_count];
            memcpy(to, dir, dl);
            to[dl] = '/';
            memcpy(to + dl + 1, names, nl);
            to[dl + 1 + nl] = '\0';
            unread_count++;
        }
        names += nl + (names[nl] == ':');
    }
}

static void hand_over(int argc, char **argv, char **envp) {
    (void)envp;
    const char *file = getenv("HR_PROMPT_FILE");
    const char *exe = getenv("HR_PROMPT_EXE");
    const char *names = getenv("HR_START_DIR_UNREAD");
    if (exe == NULL || (file == NULL && names == NULL))
        return;
    char self[4096];
    ssize_t n = readlink("/proc/self/exe", self, sizeof self - 1);
    if (n <= 0)
        return;
    self[n] = '\0';
    if (strcmp(self, exe) != 0)
        return;                               /* a launcher in between: it passes the placeholder on as it is */
    char path[4096];
    if (file != NULL && strlen(file) >= sizeof path)
        say_and_exit("its path is too long");
    strcpy(path, file != NULL ? file : "");
    if (names != NULL)
        keep_from(names);
    unsetenv("HR_START_DIR_UNREAD");
    unsetenv("HR_PROMPT_FILE");
    unsetenv("HR_PROMPT_EXE");
    unsetenv("LD_PRELOAD");
    if (path[0] == '\0')
        return;                               /* a start that hands over no prompt */
    int at = -1;
    for (int i = 1; i < argc; i++) {
        if (strcmp(argv[i], PROMPT_ARG) == 0) {
            at = i;
            break;
        }
    }
    if (at < 0)
        say_and_exit("the command line holds no place for it");
    int fd = open(path, O_RDONLY | O_CLOEXEC | O_NOFOLLOW);
    if (fd < 0)
        say_and_exit(strerror(errno));
    struct stat st;
    if (fstat(fd, &st) != 0 || !S_ISREG(st.st_mode))
        say_and_exit("it is not a file");
    /* the session's own file and no one else's to read (_prompt_handover makes it 0600, as the session): a file
     * someone else made, or one others could read, is never taken as the prompt */
    if (st.st_uid != geteuid() || (st.st_mode & 077) != 0)
        say_and_exit("it is not this program's own private file");
    char *text = malloc((size_t)st.st_size + 1);
    if (text == NULL)
        say_and_exit("out of memory");
    size_t got = 0;
    while (got < (size_t)st.st_size) {
        ssize_t r = read(fd, text + got, (size_t)st.st_size - got);
        if (r < 0 && errno == EINTR)
            continue;
        if (r <= 0)
            say_and_exit("it was cut short");
        got += (size_t)r;
    }
    text[got] = '\0';
    close(fd);
    unlink(path);                             /* the runner removes it when the turn ends in any case */
    argv[at] = text;                          /* kept for the life of the process, as an argument is */
}

/* .init_array, not a plain constructor: glibc hands these the program's argc, argv and envp. */
__attribute__((used, section(".init_array"))) static void (*hr_prompt_argv)(int, char **, char **) = hand_over;
