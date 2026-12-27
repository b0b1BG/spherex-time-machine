// Package jobs runs field builds by invoking the Python pipeline as a subprocess.
//
// The queue lives in SQLite (see db.jobs). A fixed number of workers poll it.
// The worker is always called with an argument list (exec.Command), never via
// a shell, so user input can't inject commands.
package jobs

import (
	"bufio"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"log/slog"
	"os"
	"os/exec"
	"strconv"
	"strings"
	"sync"
	"time"

	"github.com/spherex-time-machine/server/internal/db"
)

type Runner struct {
	DB        *db.DB
	Python    string // path to python in the venv
	RepoRoot  string // working dir containing the `pipeline` package
	FieldsDir string
	Workers   int
	Timeout   time.Duration
	// OnDone is called after a successful build (e.g. to import candidates).
	OnDone func(ctx context.Context, fieldID string)

	wake chan struct{}
	once sync.Once
}

func (r *Runner) Start(ctx context.Context) {
	r.once.Do(func() { r.wake = make(chan struct{}, 1) })
	if err := r.DB.ResetRunning(ctx); err != nil {
		slog.Error("reset running jobs", "err", err)
	}
	n := r.Workers
	if n < 1 {
		n = 1
	}
	for i := 0; i < n; i++ {
		go r.loop(ctx, i)
	}
}

// Wake nudges an idle worker after a new job was queued.
func (r *Runner) Wake() {
	r.once.Do(func() { r.wake = make(chan struct{}, 1) })
	select {
	case r.wake <- struct{}{}:
	default:
	}
}

func (r *Runner) loop(ctx context.Context, id int) {
	tick := time.NewTicker(5 * time.Second)
	defer tick.Stop()
	for {
		job, err := r.DB.NextQueuedJob(ctx)
		if err != nil {
			slog.Error("claim job", "err", err)
		}
		if job != nil {
			slog.Info("job start", "worker", id, "job", job.ID, "field", job.FieldID)
			err := r.run(ctx, job)
			if ferr := r.DB.FinishJob(context.Background(), job, err); ferr != nil {
				slog.Error("finish job", "err", ferr)
			}
			if err == nil && r.OnDone != nil {
				r.OnDone(ctx, job.FieldID)
			}
			slog.Info("job end", "job", job.ID, "err", err)
			continue
		}
		select {
		case <-ctx.Done():
			return
		case <-r.wake:
		case <-tick.C:
		}
	}
}

type progressLine struct {
	Progress int    `json:"progress"`
	Total    int    `json:"total"`
	Message  string `json:"message"`
}

// Args builds the worker command line (exported for tests).
func Args(j *db.Job, fieldsDir string) []string {
	return []string{
		"-m", "pipeline", "build-field",
		"--ra", strconv.FormatFloat(j.RA, 'f', 6, 64),
		"--dec", strconv.FormatFloat(j.Dec, 'f', 6, 64),
		"--size", strconv.FormatFloat(j.Size, 'f', 2, 64),
		"--out", fieldsDir,
		"--json-progress",
	}
}

func (r *Runner) run(ctx context.Context, j *db.Job) error {
	timeout := r.Timeout
	if timeout == 0 {
		timeout = 45 * time.Minute
	}
	cctx, cancel := context.WithTimeout(ctx, timeout)
	defer cancel()
	cmd := exec.CommandContext(cctx, r.Python, Args(j, r.FieldsDir)...)
	cmd.Dir = r.RepoRoot
	cmd.Env = append(os.Environ(), "PYTHONUNBUFFERED=1")
	stdout, err := cmd.StdoutPipe()
	if err != nil {
		return err
	}
	var stderr strings.Builder
	cmd.Stderr = &limitedWriter{w: &stderr, n: 64 << 10}
	if err := cmd.Start(); err != nil {
		return err
	}
	sc := bufio.NewScanner(stdout)
	for sc.Scan() {
		var p progressLine
		if json.Unmarshal(sc.Bytes(), &p) == nil && p.Total > 0 {
			if err := r.DB.UpdateJobProgress(ctx, j.ID, p.Progress, p.Total, p.Message); err != nil {
				slog.Warn("progress update", "err", err)
			}
		}
	}
	if err := cmd.Wait(); err != nil {
		if errors.Is(cctx.Err(), context.DeadlineExceeded) {
			return fmt.Errorf("build timed out after %s", timeout)
		}
		return fmt.Errorf("build failed: %s", lastLine(stderr.String()))
	}
	return nil
}

// lastLine returns the most useful line of a Python traceback (the exception).
func lastLine(s string) string {
	lines := strings.Split(strings.TrimSpace(s), "\n")
	for i := len(lines) - 1; i >= 0; i-- {
		l := strings.TrimSpace(lines[i])
		if l != "" {
			if len(l) > 300 {
				l = l[:300]
			}
			return l
		}
	}
	return "unknown error"
}

type limitedWriter struct {
	w interface{ WriteString(string) (int, error) }
	n int
}

func (l *limitedWriter) Write(p []byte) (int, error) {
	if l.n <= 0 {
		return len(p), nil
	}
	q := p
	if len(q) > l.n {
		q = q[:l.n]
	}
	l.n -= len(q)
	_, err := l.w.WriteString(string(q))
	return len(p), err
}
