// Package db wraps the SQLite database (jobs, fields, candidates, votes).
package db

import (
	"context"
	"database/sql"
	"embed"
	"errors"
	"fmt"
	"io/fs"
	"sort"
	"time"

	_ "modernc.org/sqlite" // pure-Go driver, no cgo
)

//go:embed migrations/*.sql
var migrations embed.FS

type DB struct{ *sql.DB }

func Open(path string) (*DB, error) {
	d, err := sql.Open("sqlite", path+"?_pragma=journal_mode(WAL)&_pragma=busy_timeout(5000)&_pragma=foreign_keys(1)")
	if err != nil {
		return nil, err
	}
	d.SetMaxOpenConns(1) // SQLite: one writer; keeps things simple and safe
	if err := migrate(d); err != nil {
		d.Close()
		return nil, err
	}
	return &DB{d}, nil
}

func migrate(d *sql.DB) error {
	if _, err := d.Exec(`CREATE TABLE IF NOT EXISTS schema_migrations (name TEXT PRIMARY KEY, applied_at TEXT NOT NULL)`); err != nil {
		return err
	}
	names, err := fs.Glob(migrations, "migrations/*.sql")
	if err != nil {
		return err
	}
	sort.Strings(names)
	for _, n := range names {
		var x string
		err := d.QueryRow(`SELECT name FROM schema_migrations WHERE name = ?`, n).Scan(&x)
		if err == nil {
			continue
		}
		if !errors.Is(err, sql.ErrNoRows) {
			return err
		}
		body, err := migrations.ReadFile(n)
		if err != nil {
			return err
		}
		if _, err := d.Exec(string(body)); err != nil {
			return fmt.Errorf("migration %s: %w", n, err)
		}
		if _, err := d.Exec(`INSERT INTO schema_migrations(name, applied_at) VALUES (?, ?)`, n, now()); err != nil {
			return err
		}
	}
	return nil
}

func now() string { return time.Now().UTC().Format(time.RFC3339) }

// ---------------------------------------------------------------- jobs

type Job struct {
	ID        string  `json:"id"`
	FieldID   string  `json:"field_id"`
	RA        float64 `json:"ra"`
	Dec       float64 `json:"dec"`
	Size      float64 `json:"size"`
	Status    string  `json:"status"`
	Progress  int     `json:"progress"`
	Total     int     `json:"total"`
	Message   string  `json:"message"`
	Error     string  `json:"error,omitempty"`
	CreatedAt string  `json:"created_at"`
	UpdatedAt string  `json:"updated_at"`
}

const jobCols = `id, field_id, ra, dec, size, status, progress, total, message, COALESCE(error,''), created_at, updated_at`

func scanJob(r interface{ Scan(...any) error }) (*Job, error) {
	var j Job
	err := r.Scan(&j.ID, &j.FieldID, &j.RA, &j.Dec, &j.Size, &j.Status, &j.Progress, &j.Total, &j.Message, &j.Error, &j.CreatedAt, &j.UpdatedAt)
	if err != nil {
		return nil, err
	}
	return &j, nil
}

// ActiveJobForField returns a queued/running job for the field, or nil.
func (d *DB) ActiveJobForField(ctx context.Context, fieldID string) (*Job, error) {
	j, err := scanJob(d.QueryRowContext(ctx, `SELECT `+jobCols+` FROM jobs WHERE field_id = ? AND status IN ('queued','running') ORDER BY created_at LIMIT 1`, fieldID))
	if errors.Is(err, sql.ErrNoRows) {
		return nil, nil
	}
	return j, err
}

func (d *DB) CreateJob(ctx context.Context, j *Job) error {
	t := now()
	j.CreatedAt, j.UpdatedAt, j.Status, j.Total = t, t, "queued", 10
	_, err := d.ExecContext(ctx, `INSERT INTO jobs(id, field_id, ra, dec, size, status, progress, total, message, created_at, updated_at)
		VALUES (?,?,?,?,?,?,?,?,?,?,?)`, j.ID, j.FieldID, j.RA, j.Dec, j.Size, j.Status, 0, j.Total, "Waiting in queue", t, t)
	if err != nil {
		return err
	}
	_, err = d.ExecContext(ctx, `INSERT INTO fields(id, ra, dec, size, status) VALUES (?,?,?,?, 'queued')
		ON CONFLICT(id) DO UPDATE SET status = 'queued'`, j.FieldID, j.RA, j.Dec, j.Size)
	return err
}

func (d *DB) GetJob(ctx context.Context, id string) (*Job, error) {
	j, err := scanJob(d.QueryRowContext(ctx, `SELECT `+jobCols+` FROM jobs WHERE id = ?`, id))
	if errors.Is(err, sql.ErrNoRows) {
		return nil, nil
	}
	return j, err
}

// NextQueuedJob atomically claims the oldest queued job.
func (d *DB) NextQueuedJob(ctx context.Context) (*Job, error) {
	j, err := scanJob(d.QueryRowContext(ctx, `UPDATE jobs SET status = 'running', updated_at = ?
		WHERE id = (SELECT id FROM jobs WHERE status = 'queued' ORDER BY created_at LIMIT 1)
		RETURNING `+jobCols, now()))
	if errors.Is(err, sql.ErrNoRows) {
		return nil, nil
	}
	return j, err
}

func (d *DB) UpdateJobProgress(ctx context.Context, id string, progress, total int, msg string) error {
	_, err := d.ExecContext(ctx, `UPDATE jobs SET progress = ?, total = ?, message = ?, updated_at = ? WHERE id = ?`, progress, total, msg, now(), id)
	return err
}

func (d *DB) FinishJob(ctx context.Context, j *Job, jobErr error) error {
	status, fieldStatus, errText := "done", "ready", ""
	if jobErr != nil {
		status, fieldStatus, errText = "failed", "failed", jobErr.Error()
	}
	if _, err := d.ExecContext(ctx, `UPDATE jobs SET status = ?, error = NULLIF(?, ''), updated_at = ? WHERE id = ?`, status, errText, now(), j.ID); err != nil {
		return err
	}
	_, err := d.ExecContext(ctx, `UPDATE fields SET status = ?, built_at = CASE WHEN ? = 'ready' THEN ? ELSE built_at END WHERE id = ?`,
		fieldStatus, fieldStatus, now(), j.FieldID)
	return err
}

// ResetRunning re-queues jobs left "running" by a crashed server.
func (d *DB) ResetRunning(ctx context.Context) error {
	_, err := d.ExecContext(ctx, `UPDATE jobs SET status = 'queued', message = 'Restarted' WHERE status = 'running'`)
	return err
}

func (d *DB) QueueLength(ctx context.Context) (int, error) {
	var n int
	err := d.QueryRowContext(ctx, `SELECT COUNT(*) FROM jobs WHERE status IN ('queued','running')`).Scan(&n)
	return n, err
}

// ---------------------------------------------------------------- candidates & votes

type Candidate struct {
	ID      string  `json:"id"`
	FieldID string  `json:"field_id"`
	Data    string  `json:"-"`
	Score   float64 `json:"score"`
	Label   string  `json:"label"`
}

func (d *DB) UpsertCandidates(ctx context.Context, fieldID string, cs []Candidate) error {
	tx, err := d.BeginTx(ctx, nil)
	if err != nil {
		return err
	}
	defer tx.Rollback() //nolint:errcheck
	// A rebuild replaces the field's candidate list; votes are kept (keyed by id).
	if _, err := tx.ExecContext(ctx, `DELETE FROM candidates WHERE field_id = ?`, fieldID); err != nil {
		return err
	}
	for _, c := range cs {
		if _, err := tx.ExecContext(ctx, `INSERT INTO candidates(id, field_id, data_json, score, label) VALUES (?,?,?,?,?)
			ON CONFLICT(id) DO UPDATE SET data_json = excluded.data_json, score = excluded.score, label = excluded.label`,
			c.ID, fieldID, c.Data, c.Score, c.Label); err != nil {
			return err
		}
	}
	return tx.Commit()
}

func (d *DB) CandidateExists(ctx context.Context, id string) (string, bool, error) {
	var label string
	err := d.QueryRowContext(ctx, `SELECT label FROM candidates WHERE id = ?`, id).Scan(&label)
	if errors.Is(err, sql.ErrNoRows) {
		return "", false, nil
	}
	return label, err == nil, err
}

func (d *DB) EnsureSession(ctx context.Context, id string) error {
	_, err := d.ExecContext(ctx, `INSERT INTO sessions(id, created_at) VALUES (?, ?) ON CONFLICT(id) DO NOTHING`, id, now())
	return err
}

// RecordVote stores (or replaces) a session's vote. For known-answer test items
// it also updates the session's reliability score.
func (d *DB) RecordVote(ctx context.Context, candidateID, sessionID, answer, nickname, testLabel string) error {
	tx, err := d.BeginTx(ctx, nil)
	if err != nil {
		return err
	}
	defer tx.Rollback() //nolint:errcheck
	res, err := tx.ExecContext(ctx, `INSERT INTO votes(candidate_id, session_id, answer, nickname, created_at) VALUES (?,?,?,NULLIF(?,''),?)
		ON CONFLICT(candidate_id, session_id) DO NOTHING`, candidateID, sessionID, answer, nickname, now())
	if err != nil {
		return err
	}
	if n, _ := res.RowsAffected(); n == 1 && (testLabel == "test-moved" || testLabel == "test-static") {
		right := 0
		if (testLabel == "test-moved" && answer == "moved") || (testLabel == "test-static" && answer == "static") {
			right = 1
		}
		if _, err := tx.ExecContext(ctx, `UPDATE sessions SET tests_seen = tests_seen + 1, tests_right = tests_right + ? WHERE id = ?`, right, sessionID); err != nil {
			return err
		}
	}
	return tx.Commit()
}

type Tally struct {
	CandidateID string         `json:"candidate_id"`
	FieldID     string         `json:"field_id"`
	Score       float64        `json:"score"`
	Label       string         `json:"label"`
	Votes       map[string]int `json:"votes"`
	// Reliability-weighted fraction of "moved" answers (0..1).
	Agreement   float64 `json:"agreement"`
	FirstSpot   string  `json:"first_spotter,omitempty"`
	TotalVoters int     `json:"total_voters"`
	Data        string  `json:"-"`
}

// Tallies returns vote tallies; weights each vote by the voter's accuracy on
// known-answer test items (Laplace-smoothed so new voters count ~0.5).
func (d *DB) Tallies(ctx context.Context, fieldID string, onlyUnknown bool, limit int) ([]Tally, error) {
	q := `SELECT c.id, c.field_id, c.score, c.label, c.data_json, v.answer, COALESCE(v.nickname,''),
	             (s.tests_right + 1.0) / (s.tests_seen + 2.0)
	      FROM candidates c
	      LEFT JOIN votes v ON v.candidate_id = c.id
	      LEFT JOIN sessions s ON s.id = v.session_id
	      WHERE c.label NOT LIKE 'test-%'`
	args := []any{}
	if fieldID != "" {
		q += ` AND c.field_id = ?`
		args = append(args, fieldID)
	}
	if onlyUnknown {
		q += ` AND c.label = 'unknown'`
	}
	q += ` ORDER BY c.id, v.created_at`
	rows, err := d.QueryContext(ctx, q, args...)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	byID := map[string]*Tally{}
	weights := map[string][2]float64{}
	var order []string
	for rows.Next() {
		var id, fid, label, data string
		var score float64
		var answer, nick sql.NullString
		var rel sql.NullFloat64
		if err := rows.Scan(&id, &fid, &score, &label, &data, &answer, &nick, &rel); err != nil {
			return nil, err
		}
		t, ok := byID[id]
		if !ok {
			t = &Tally{CandidateID: id, FieldID: fid, Score: score, Label: label, Votes: map[string]int{}, Data: data}
			byID[id] = t
			order = append(order, id)
		}
		if answer.Valid {
			t.Votes[answer.String]++
			t.TotalVoters++
			w := 0.5
			if rel.Valid {
				w = rel.Float64
			}
			acc := weights[id]
			acc[1] += w
			if answer.String == "moved" {
				acc[0] += w
				if t.FirstSpot == "" && nick.String != "" {
					t.FirstSpot = nick.String
				}
			}
			weights[id] = acc
		}
	}
	out := make([]Tally, 0, len(order))
	for _, id := range order {
		t := byID[id]
		if w := weights[id]; w[1] > 0 {
			t.Agreement = w[0] / w[1]
		}
		out = append(out, *t)
	}
	sort.SliceStable(out, func(i, j int) bool {
		if out[i].Agreement != out[j].Agreement {
			return out[i].Agreement > out[j].Agreement
		}
		return out[i].Score > out[j].Score
	})
	if limit > 0 && len(out) > limit {
		out = out[:limit]
	}
	return out, rows.Err()
}

// RandomCandidate picks a candidate for the game; tests are mixed in by the caller.
func (d *DB) RandomCandidate(ctx context.Context, labelLike string, excludeSession string) (*Candidate, error) {
	var c Candidate
	err := d.QueryRowContext(ctx, `SELECT id, field_id, data_json, score, label FROM candidates
		WHERE label LIKE ? AND id NOT IN (SELECT candidate_id FROM votes WHERE session_id = ?)
		ORDER BY RANDOM() LIMIT 1`, labelLike, excludeSession).Scan(&c.ID, &c.FieldID, &c.Data, &c.Score, &c.Label)
	if errors.Is(err, sql.ErrNoRows) {
		return nil, nil
	}
	return &c, err
}
