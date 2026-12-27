// Command server is the SPHEREx Sky Time Machine API + static file server.
package main

import (
	"context"
	"errors"
	"flag"
	"log/slog"
	"net/http"
	"os"
	"os/signal"
	"path/filepath"
	"strconv"
	"syscall"
	"time"

	"github.com/spherex-time-machine/server/internal/api"
	"github.com/spherex-time-machine/server/internal/db"
	"github.com/spherex-time-machine/server/internal/jobs"
	"github.com/spherex-time-machine/server/internal/resolve"
)

func env(k, def string) string {
	if v := os.Getenv(k); v != "" {
		return v
	}
	return def
}

func main() {
	root, _ := filepath.Abs(env("STM_ROOT", ".."))
	addr := flag.String("addr", env("STM_ADDR", ":8090"), "listen address")
	flag.Parse()

	slog.SetDefault(slog.New(slog.NewTextHandler(os.Stderr, nil)))
	fieldsDir := env("STM_FIELDS_DIR", filepath.Join(root, "data", "fields"))
	cacheDir := env("STM_CACHE_DIR", filepath.Join(root, "data", "cache"))
	_ = os.MkdirAll(fieldsDir, 0o755)
	_ = os.MkdirAll(cacheDir, 0o755)

	database, err := db.Open(env("STM_DB", filepath.Join(root, "data", "stm.db")))
	if err != nil {
		slog.Error("open db", "err", err)
		os.Exit(1)
	}
	defer database.Close()

	workers, _ := strconv.Atoi(env("STM_WORKERS", "1"))
	python := env("STM_PYTHON", filepath.Join(root, ".venv", "bin", "python"))
	srv := &api.Server{
		DB:            database,
		Resolver:      resolve.New(),
		FieldsDir:     fieldsDir,
		WebDir:        env("STM_WEB_DIR", filepath.Join(root, "web")),
		CacheDir:      cacheDir,
		Python:        python,
		RepoRoot:      root,
		CORSOrigin:    os.Getenv("STM_CORS_ORIGIN"),
		TrustProxy:    os.Getenv("STM_TRUST_PROXY") == "1",
		BuildsEnabled: env("STM_BUILDS", "1") == "1",
	}
	runner := &jobs.Runner{DB: database, Python: python, RepoRoot: root, FieldsDir: fieldsDir, Workers: workers}
	srv.Runner = runner

	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()
	runner.OnDone = func(ctx context.Context, fieldID string) {
		if err := srv.ImportCandidates(ctx, fieldID); err != nil {
			slog.Warn("import candidates", "field", fieldID, "err", err)
		}
	}
	srv.ImportAll(ctx)
	if srv.BuildsEnabled {
		runner.Start(ctx)
	}

	hs := &http.Server{
		Addr:              *addr,
		Handler:           srv.Handler(),
		ReadHeaderTimeout: 10 * time.Second,
		WriteTimeout:      120 * time.Second,
		IdleTimeout:       120 * time.Second,
	}
	go func() {
		<-ctx.Done()
		sctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
		defer cancel()
		_ = hs.Shutdown(sctx)
	}()
	slog.Info("listening", "addr", *addr, "fields", fieldsDir, "builds", srv.BuildsEnabled)
	if err := hs.ListenAndServe(); err != nil && !errors.Is(err, http.ErrServerClosed) {
		slog.Error("server", "err", err)
		os.Exit(1)
	}
}
