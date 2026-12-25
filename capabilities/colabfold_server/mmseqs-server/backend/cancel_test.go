package main

import (
	"errors"
	"os"
	"os/exec"
	"path/filepath"
	"syscall"
	"testing"
	"time"
)

type memoryJobs struct {
	statuses map[Id]Status
	sets     []Status
}

func (m *memoryJobs) SetStatus(id Id, status Status) error {
	m.sets = append(m.sets, status)
	m.statuses[id] = status
	return nil
}

func (m *memoryJobs) Status(id Id) (Status, error) {
	status, ok := m.statuses[id]
	if !ok {
		return StatusUnknown, nil
	}
	return status, nil
}

func (m *memoryJobs) GetTicket(id Id) (Ticket, error) {
	if !validId(string(id)) {
		return Ticket{id, StatusUnknown}, errors.New("Invalid ID")
	}
	status, err := m.Status(id)
	return Ticket{id, status}, err
}

func (m *memoryJobs) NewJob(JobRequest, string, bool) (Ticket, error) {
	return Ticket{}, errors.New("not implemented")
}

func (m *memoryJobs) MultiStatus([]string) ([]Ticket, error) {
	return nil, errors.New("not implemented")
}

func (m *memoryJobs) Dequeue() (*Ticket, error) {
	return nil, errors.New("not implemented")
}

func (m *memoryJobs) QueueLength() (int, error) {
	return 0, nil
}

const jobId Id = "Cj89Bva-F-eNuhG2oDcjiu5bvEPXvMbyJyaJYQ"

func startStage(t *testing.T, workdir string) *exec.Cmd {
	t.Helper()
	if err := os.MkdirAll(workdir, 0o755); err != nil {
		t.Fatal(err)
	}
	cmd := exec.Command("sleep", "300")
	cmd.Dir = workdir
	cmd.SysProcAttr = &syscall.SysProcAttr{Setpgid: true}
	if err := cmd.Start(); err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = syscall.Kill(-cmd.Process.Pid, syscall.SIGKILL) })
	return cmd
}

func exitsAfterCancel(t *testing.T, cmd *exec.Cmd) bool {
	t.Helper()
	done := make(chan error, 1)
	go func() { done <- cmd.Wait() }()
	select {
	case <-done:
		return true
	case <-time.After(10 * time.Second):
		return false
	}
}

func staysAlive(cmd *exec.Cmd) bool {
	done := make(chan error, 1)
	go func() { done <- cmd.Wait() }()
	select {
	case <-done:
		return false
	case <-time.After(300 * time.Millisecond):
		return true
	}
}

func cancelledConfig(t *testing.T) ConfigRoot {
	root := t.TempDir()
	return ConfigRoot{Paths: ConfigPaths{Results: root}}
}

func TestCancelKillsTheStagesOfARunningJob(t *testing.T) {
	jobs := &memoryJobs{statuses: map[Id]Status{jobId: StatusRunning}}
	config := cancelledConfig(t)
	cmd := startStage(t, filepath.Join(config.Paths.Results, string(jobId)))

	status, err := CancelJob(jobs, config, jobId)

	if err != nil || status != StatusError {
		t.Fatalf("got status %v err %v, want ERROR and no error", status, err)
	}
	if !exitsAfterCancel(t, cmd) {
		t.Fatal("a cancelled running job still has a live stage")
	}
	if jobs.statuses[jobId] != StatusError {
		t.Fatalf("ticket status is %v, want ERROR", jobs.statuses[jobId])
	}
}

func TestCancelKillsTheStagesAnErroredJobLeftBehind(t *testing.T) {
	jobs := &memoryJobs{statuses: map[Id]Status{jobId: StatusError}}
	config := cancelledConfig(t)
	cmd := startStage(t, filepath.Join(config.Paths.Results, string(jobId)))

	status, err := CancelJob(jobs, config, jobId)

	if err != nil || status != StatusError {
		t.Fatalf("got status %v err %v, want ERROR and no error", status, err)
	}
	if !exitsAfterCancel(t, cmd) {
		t.Fatal("an errored job keeps its orphaned stages after a cancel")
	}
}

func TestCancelLeavesACompletedJobUntouched(t *testing.T) {
	jobs := &memoryJobs{statuses: map[Id]Status{jobId: StatusComplete}}
	config := cancelledConfig(t)
	cmd := startStage(t, filepath.Join(config.Paths.Results, string(jobId)))

	status, err := CancelJob(jobs, config, jobId)

	if err != nil || status != StatusComplete {
		t.Fatalf("got status %v err %v, want COMPLETE and no error", status, err)
	}
	if !staysAlive(cmd) {
		t.Fatal("a completed job was disturbed by a cancel")
	}
	if len(jobs.sets) != 0 {
		t.Fatalf("a completed job had its status rewritten to %v", jobs.sets)
	}
}

func TestCancelKillsAStageNamedOnTheCommandLine(t *testing.T) {
	jobs := &memoryJobs{statuses: map[Id]Status{jobId: StatusRunning}}
	config := cancelledConfig(t)
	workdir := filepath.Join(config.Paths.Results, string(jobId))
	if err := os.MkdirAll(workdir, 0o755); err != nil {
		t.Fatal(err)
	}
	cmd := exec.Command("sleep", "300", workdir)
	cmd.SysProcAttr = &syscall.SysProcAttr{Setpgid: true}
	if err := cmd.Start(); err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = syscall.Kill(-cmd.Process.Pid, syscall.SIGKILL) })

	if _, err := CancelJob(jobs, config, jobId); err != nil {
		t.Fatal(err)
	}
	if !exitsAfterCancel(t, cmd) {
		t.Fatal("a stage whose command line names the workdir survived the cancel")
	}
}

func TestCancelSparesAProcessOutsideTheJob(t *testing.T) {
	jobs := &memoryJobs{statuses: map[Id]Status{jobId: StatusRunning}}
	config := cancelledConfig(t)
	startStage(t, filepath.Join(config.Paths.Results, string(jobId)))
	bystander := startStage(t, filepath.Join(config.Paths.Results, "another-job"))

	if _, err := CancelJob(jobs, config, jobId); err != nil {
		t.Fatal(err)
	}
	if !staysAlive(bystander) {
		t.Fatal("a process of another job was killed")
	}
}

func TestCancelRemovesTheWorkdirOfAKilledJob(t *testing.T) {
	jobs := &memoryJobs{statuses: map[Id]Status{jobId: StatusPending}}
	config := cancelledConfig(t)
	startStage(t, filepath.Join(config.Paths.Results, string(jobId)))

	if _, err := CancelJob(jobs, config, jobId); err != nil {
		t.Fatal(err)
	}
	if _, err := os.Stat(filepath.Join(config.Paths.Results, string(jobId))); !os.IsNotExist(err) {
		t.Fatalf("workdir still exists after a cancel (stat err %v)", err)
	}
}

func TestCancelOfAnUnknownTicketChangesNothing(t *testing.T) {
	jobs := &memoryJobs{statuses: map[Id]Status{}}
	config := cancelledConfig(t)

	status, err := CancelJob(jobs, config, jobId)

	if err != nil || status != StatusUnknown {
		t.Fatalf("got status %v err %v, want UNKNOWN and no error", status, err)
	}
	if len(jobs.sets) != 0 {
		t.Fatalf("an unknown ticket had its status set to %v", jobs.sets)
	}
}

func TestCancelRejectsAMalformedTicket(t *testing.T) {
	jobs := &memoryJobs{statuses: map[Id]Status{}}
	for _, id := range []Id{"../escape", "", "short", jobId + "x"} {
		if _, err := CancelJob(jobs, cancelledConfig(t), id); err == nil {
			t.Fatalf("malformed ticket id %q was accepted", id)
		}
	}
	if len(jobs.sets) != 0 {
		t.Fatalf("a malformed ticket had a status set to %v", jobs.sets)
	}
}
