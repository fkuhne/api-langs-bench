// Package clock is the fake's clock: monotonic time, and a wait until a given time
// (contract/README.md#the-pace).
package clock

import (
	"context"
	"time"

	"golang.org/x/sys/unix"
)

// Clock tells the time, and waits until one.
type Clock interface {
	Now() time.Time
	// SleepUntil waits until deadline, or until ctx ends, and then returns ctx's error.
	SleepUntil(ctx context.Context, deadline time.Time) error
	// Monotonic is the kernel's CLOCK_MONOTONIC, which every container on one machine shares,
	// so another container can compare its own reading with it (spec/decisions/0031).
	Monotonic() time.Duration
}

// System is Go's own clock: time.Now's monotonic reading, and a timer.
type System struct{}

// Now is time.Now.
func (System) Now() time.Time { return time.Now() }

// SleepUntil waits until deadline; at once if it has passed, so delays don't add up.
func (System) SleepUntil(ctx context.Context, deadline time.Time) error {
	delay := time.Until(deadline)
	if delay <= 0 {
		return ctx.Err()
	}
	timer := time.NewTimer(delay)
	defer timer.Stop()
	select {
	case <-ctx.Done():
		return ctx.Err()
	case <-timer.C:
		return nil
	}
}

// Monotonic reads CLOCK_MONOTONIC. Go's own monotonic reading counts from the process's start,
// so it can't be compared with another process's. It's 0 if the clock can't be read, which
// Linux doesn't do for this clock.
func (System) Monotonic() time.Duration {
	var now unix.Timespec
	if err := unix.ClockGettime(unix.CLOCK_MONOTONIC, &now); err != nil {
		return 0
	}
	return time.Duration(now.Nano())
}
