//! What every store promises, checked on each one there is, see lab.rs.
use super::{Jobs, Place, Reply};
use crate::lab::{self, Kind, Lab};
use std::{
    collections::HashSet,
    thread,
    time::{Duration, Instant},
};

impl Lab {
    fn place(&self) -> Place {
        let (url, name, ca) = match &self.kind {
            Kind::File(path) => (path.to_str().unwrap().to_owned(), None, None),
            Kind::Server(url) | Kind::Redis(url) => {
                (url.clone(), Some(self.name.clone()), self.authority())
            }
        };
        Place {
            url,
            ca,
            name,
            private: false,
        }
    }

    /// The same server, for another role with the password `fixture`.
    fn place_of(&self, role: &str) -> Place {
        let mut place = self.place();
        let (scheme, rest) = place.url.split_once("://").unwrap();
        let host = rest.split_once('@').unwrap().1;
        place.url = format!("{scheme}://{role}:fixture@{host}");
        place
    }

    fn open(&self) -> Jobs {
        Jobs::open_with(self.place()).unwrap()
    }
}

fn each(test: impl Fn(&Lab)) {
    lab::each("jobs", test);
}

fn run(jobs: &mut Jobs, fields: &[&str]) -> Reply {
    let fields: Vec<String> = fields.iter().map(|f| f.to_string()).collect();
    jobs.call(&fields)
}

/// The words of `line`.
fn ask(jobs: &mut Jobs, line: &str) -> Reply {
    run(jobs, &line.split(' ').collect::<Vec<_>>())
}

fn add(jobs: &mut Jobs, name: &str, payload: &str, delay: &str, max: &str, key: &str) -> String {
    run(jobs, &["queue.enqueue", name, payload, delay, max, key]).unwrap()[0].clone()
}

fn pause(ms: u64) {
    thread::sleep(Duration::from_millis(ms));
}

/// Asks again for a while when the store was too busy, which changes nothing.
fn patient(jobs: &mut Jobs, fields: &[&str]) -> Reply {
    let end = Instant::now() + Duration::from_secs(30);
    loop {
        match run(jobs, fields) {
            Err("storage" | "unavailable") if Instant::now() < end => pause(5),
            reply => return reply,
        }
    }
}

/// `work` on eight connections at the same moment.
fn race<T: Send>(lab: &Lab, work: impl Fn(&mut Jobs, usize) -> T + Sync) -> Vec<T> {
    lab::race(|| lab.open(), work)
}

#[test]
fn the_provider_knows_the_job_that_its_program_runs() {
    each(|lab| {
        let mut jobs = lab.open();
        assert!(ask(&mut jobs, "queue.held").unwrap().is_empty());
        assert!(
            ask(&mut jobs, "queue.holding 7 2 5 mail")
                .unwrap()
                .is_empty()
        );
        assert_eq!(
            ask(&mut jobs, "queue.held").unwrap(),
            ["7", "2", "5", "mail"]
        );
        for line in ["queue.holding 0 1 1 mail", "queue.holding 7 2 101 mail"] {
            assert!(ask(&mut jobs, line).is_err(), "{line}");
        }
        assert!(ask(&mut jobs, "queue.holding").unwrap().is_empty());
        assert!(ask(&mut jobs, "queue.held").unwrap().is_empty());
    });
}

/// One call of a store can take more than a second on a busy machine. What is
/// asked about a held job is asked of a long lease, and a short one is only
/// used where the test waits until it has ended.
#[test]
fn a_lease_belongs_to_one_worker_until_its_deadline() {
    each(|lab| {
        let mut jobs = lab.open();
        let now = |jobs: &mut Jobs| ask(jobs, "queue.now").unwrap()[0].parse::<i64>().unwrap();
        // While held, a job is nobody else's, also on its last attempt.
        for max in ["2", "1"] {
            add(&mut jobs, "held", "", "0", max, "");
            ask(&mut jobs, "queue.reserve held 60").unwrap();
            assert_eq!(ask(&mut jobs, "queue.reserve held 60"), Err("empty"));
        }
        assert_eq!(ask(&mut jobs, "queue.failed held").unwrap(), ["0"]);

        assert_eq!(ask(&mut jobs, "queue.reserve work 60"), Err("empty"));
        let text = "one\nline \"é\" 雪";
        let first = add(&mut jobs, "work", text, "0", "2", "");
        let second = add(&mut jobs, "work", "", "0", "2", "");
        assert!(first.parse::<i64>().unwrap() < second.parse().unwrap());
        let before = now(&mut jobs);
        let held = ask(&mut jobs, "queue.reserve work 1").unwrap();
        assert_eq!(held[..3], [first.as_str(), text, "1"]);
        assert_eq!(held[3].len(), 64);
        let deadline: i64 = held[4].parse().unwrap();
        assert!((before + 1000..=now(&mut jobs) + 1001).contains(&deadline));
        let other = ask(&mut jobs, "queue.reserve work 60").unwrap();
        assert_eq!(other[0], second);
        // Another queue has none, and nobody else's lease changes a job.
        assert_eq!(ask(&mut jobs, "queue.reserve elsewhere 60"), Err("empty"));
        let wrong = run(&mut jobs, &["queue.ack", &first, &other[3]]);
        assert_eq!(wrong.unwrap(), ["0"]);
        pause(1100);
        // Late: the job is ready again, and only the new lease counts.
        for fields in [
            &["queue.ack", &first, &held[3]][..],
            &["queue.retry", &first, &held[3], "0"],
        ] {
            assert_eq!(run(&mut jobs, fields).unwrap(), ["0"]);
        }
        let again = ask(&mut jobs, "queue.reserve work 1").unwrap();
        assert_eq!(again[..3], [first.as_str(), text, "2"]);
        assert_ne!(again[3], held[3]);
        pause(1100);
        // The last attempt ended without an answer, so the job has failed.
        assert_eq!(ask(&mut jobs, "queue.reserve work 1"), Err("empty"));
        assert_eq!(
            ask(&mut jobs, "queue.failedIds work 0 100").unwrap(),
            [first.as_str()]
        );
        let done = run(&mut jobs, &["queue.ack", &second, &other[3]]);
        assert_eq!(done.unwrap(), ["1"]);
    });
}

#[test]
fn a_job_that_is_given_up_stays_where_it_is() {
    each(|lab| {
        let mut jobs = lab.open();
        let id = add(&mut jobs, "given", "text", "0", "5", "once");
        let held = ask(&mut jobs, "queue.reserve given 60").unwrap();
        let wrong = run(&mut jobs, &["queue.giveUp", &id, &"0".repeat(64)]);
        assert_eq!(wrong.unwrap(), ["0"]);
        let gone = run(&mut jobs, &["queue.giveUp", &id, &held[3]]);
        assert_eq!(gone.unwrap(), ["1"]);
        assert_eq!(ask(&mut jobs, "queue.reserve given 60"), Err("empty"));
        assert_eq!(
            ask(&mut jobs, "queue.failedIds given 0 100").unwrap(),
            [id.as_str()]
        );
        // The key holds as for any failed job, and a rerun has all attempts again.
        assert_eq!(add(&mut jobs, "given", "text", "0", "5", "once"), id);
        let rerun = run(&mut jobs, &["queue.retryFailed", "given", &id]);
        assert_eq!(rerun.unwrap(), ["1"]);
        for attempt in ["1", "2"] {
            let held = ask(&mut jobs, "queue.reserve given 60").unwrap();
            assert_eq!(held[2], attempt);
            run(&mut jobs, &["queue.retry", &id, &held[3], "0"]).unwrap();
        }
        // A handler that ran past its lease still ends the job, unless another has it.
        let id = add(&mut jobs, "late", "", "0", "5", "");
        let old = ask(&mut jobs, "queue.reserve late 1").unwrap();
        pause(1100);
        let new = ask(&mut jobs, "queue.reserve late 1").unwrap();
        let gone = run(&mut jobs, &["queue.giveUp", &id, &old[3]]);
        assert_eq!(gone.unwrap(), ["0"]);
        pause(1100);
        let gone = run(&mut jobs, &["queue.giveUp", &id, &new[3]]);
        assert_eq!(gone.unwrap(), ["1"]);
        assert_eq!(ask(&mut jobs, "queue.reserve late 60"), Err("empty"));
    });
}

#[test]
fn jobs_come_in_the_order_they_are_due() {
    each(|lab| {
        let mut jobs = lab.open();
        add(&mut jobs, "work", "late", "3", "3", "");
        for text in ["a", "b", "c"] {
            add(&mut jobs, "work", text, "0", "3", "");
        }
        add(&mut jobs, "work", "far", "60", "3", "");
        pause(3100);
        // By when each is due, not by when it came. One that is not due stays.
        let mut seen = vec![];
        while let Ok(job) = ask(&mut jobs, "queue.reserve work 60") {
            seen.push(job[1].clone());
        }
        assert_eq!(seen, ["a", "b", "c", "late"]);
    });
}

#[test]
fn a_key_stands_for_one_outstanding_job() {
    each(|lab| {
        let mut jobs = lab.open();
        let first = add(&mut jobs, "work", "data", "0", "1", "k");
        assert_eq!(add(&mut jobs, "work", "data", "9", "1", "k"), first);
        assert_ne!(add(&mut jobs, "other", "data", "0", "1", "k"), first);
        for (payload, max) in [("else", "1"), ("data", "2")] {
            let again = run(
                &mut jobs,
                &["queue.enqueue", "work", payload, "0", max, "k"],
            );
            assert_eq!(again, Err("conflict"));
        }
        let same = race(lab, |jobs, _| add(jobs, "work", "race", "0", "1", "r"));
        assert_eq!(same.iter().collect::<HashSet<_>>().len(), 1);
        // A failed job keeps its key. Acknowledging one gives it back.
        let held = ask(&mut jobs, "queue.reserve work 60").unwrap();
        run(&mut jobs, &["queue.retry", &first, &held[3], "0"]).unwrap();
        assert_eq!(add(&mut jobs, "work", "data", "0", "1", "k"), first);
        run(&mut jobs, &["queue.forgetFailed", "work", &first]).unwrap();
        let next = add(&mut jobs, "work", "data", "0", "1", "k");
        assert!(next.parse::<i64>().unwrap() > first.parse().unwrap());
    });
}

#[test]
fn a_new_job_may_wait_366_days() {
    each(|lab| {
        let mut jobs = lab.open();
        add(&mut jobs, "work", "data", "31622400", "1", "");
        assert_eq!(ask(&mut jobs, "queue.reserve work 60"), Err("empty"));
        for delay in ["31622401", "-1"] {
            let fields = ["queue.enqueue", "work", "data", delay, "1", ""];
            assert_eq!(run(&mut jobs, &fields), Err("input"));
        }
    });
}

#[test]
fn failed_jobs_are_listed_run_again_and_removed() {
    each(|lab| {
        let mut jobs = lab.open();
        let mut ids = vec![];
        for n in 0..5 {
            ids.push(add(&mut jobs, "work", &format!("job {n}"), "0", "1", ""));
            let held = ask(&mut jobs, "queue.reserve work 60").unwrap();
            // A delay after the last attempt does not bring the job back.
            let delay = if n == 4 { "100" } else { "0" };
            run(&mut jobs, &["queue.retry", &held[0], &held[3], delay]).unwrap();
        }
        assert_eq!(ask(&mut jobs, "queue.failed work").unwrap(), ["5"]);
        assert_eq!(
            ask(&mut jobs, "queue.failedIds work 0 2").unwrap(),
            ids[..2]
        );
        let page = run(&mut jobs, &["queue.failedIds", "work", &ids[1], "100"]);
        assert_eq!(page.unwrap(), ids[2..]);
        let seen = run(&mut jobs, &["queue.inspectFailed", "work", &ids[3]]);
        assert_eq!(seen.unwrap(), ["job 3", "1"]);
        for op in ["queue.retryFailed", "queue.forgetFailed"] {
            assert_eq!(run(&mut jobs, &[op, "other", &ids[3]]).unwrap(), ["0"]);
        }
        let missing = run(&mut jobs, &["queue.inspectFailed", "other", &ids[3]]);
        assert_eq!(missing, Err("missing"));
        assert_eq!(
            run(&mut jobs, &["queue.retryFailed", "work", &ids[3]]).unwrap(),
            ["1"]
        );
        assert_eq!(
            run(&mut jobs, &["queue.retryFailed", "work", &ids[3]]).unwrap(),
            ["0"]
        );
        let held = ask(&mut jobs, "queue.reserve work 60").unwrap();
        assert_eq!(held[..3], [ids[3].as_str(), "job 3", "1"]);
        // Running, so out of reach.
        assert_eq!(
            run(&mut jobs, &["queue.forgetFailed", "work", &ids[3]]).unwrap(),
            ["0"]
        );
        assert_eq!(
            run(&mut jobs, &["queue.forgetFailed", "work", &ids[0]]).unwrap(),
            ["1"]
        );
        assert_eq!(
            ask(&mut jobs, "queue.pruneFailed work 1000").unwrap(),
            ["0"]
        );
        // The age of the last one starts after its delay.
        assert_eq!(ask(&mut jobs, "queue.pruneFailed work 0").unwrap(), ["2"]);
        assert_eq!(
            ask(&mut jobs, "queue.failedIds work 0 100").unwrap(),
            [ids[4].as_str()]
        );
    });
}

#[test]
fn waiting_jobs_are_counted_listed_and_cleared() {
    each(|lab| {
        let mut jobs = lab.open();
        assert_eq!(
            ask(&mut jobs, "queue.waiting work").unwrap(),
            ["0", "0", "0"]
        );
        let failing = add(&mut jobs, "work", "failing", "0", "1", "");
        let held = ask(&mut jobs, "queue.reserve work 60").unwrap();
        run(&mut jobs, &["queue.retry", &failing, &held[3], "0"]).unwrap();
        let last = add(&mut jobs, "work", "last try", "0", "1", "");
        let running = ask(&mut jobs, "queue.reserve work 60").unwrap();
        assert_eq!(running[0], last);
        // One with an attempt left, held as long.
        add(&mut jobs, "work", "tried", "0", "2", "");
        ask(&mut jobs, "queue.reserve work 60").unwrap();
        assert_eq!(
            ask(&mut jobs, "queue.waiting work").unwrap(),
            ["0", "0", "2"]
        );
        let expired = add(&mut jobs, "work", "expired", "0", "2", "");
        ask(&mut jobs, "queue.reserve work 1").unwrap();
        pause(1100);
        let ready = add(&mut jobs, "work", "ready", "0", "3", "key");
        let later = add(&mut jobs, "work", "later", "100", "3", "");
        add(&mut jobs, "other", "other", "0", "3", "");
        assert_eq!(
            ask(&mut jobs, "queue.waiting work").unwrap(),
            ["2", "1", "2"]
        );
        let ids = ask(&mut jobs, "queue.waitingIds work 0 100").unwrap();
        assert_eq!(ids, [expired.as_str(), &ready, &later]);
        let page = run(&mut jobs, &["queue.waitingIds", "work", &expired, "1"]);
        assert_eq!(page.unwrap(), [ready.as_str()]);
        let seen = run(&mut jobs, &["queue.inspectWaiting", "work", &expired]);
        assert_eq!(seen.unwrap(), ["expired", "1", "2", "0"]);
        let seen = run(&mut jobs, &["queue.inspectWaiting", "work", &later]).unwrap();
        assert_eq!(seen[..3], ["later", "0", "3"]);
        assert!((90_000..=100_000).contains(&seen[3].parse::<i64>().unwrap()));
        for id in [&failing, &last] {
            let missing = run(&mut jobs, &["queue.inspectWaiting", "work", id]);
            assert_eq!(missing, Err("missing"));
        }
        // The running and the failed job stay, and the keys are free again.
        assert_eq!(ask(&mut jobs, "queue.clear work").unwrap(), ["3"]);
        assert_eq!(ask(&mut jobs, "queue.clear work").unwrap(), ["0"]);
        assert_eq!(
            ask(&mut jobs, "queue.waiting work").unwrap(),
            ["0", "0", "2"]
        );
        assert_eq!(ask(&mut jobs, "queue.failed work").unwrap(), ["1"]);
        assert_eq!(
            ask(&mut jobs, "queue.waiting other").unwrap(),
            ["1", "0", "0"]
        );
        assert_ne!(add(&mut jobs, "work", "new", "0", "3", "key"), ready);
        assert_eq!(
            run(&mut jobs, &["queue.ack", &last, &running[3]]).unwrap(),
            ["1"]
        );
    });
}

#[test]
fn a_waiting_job_is_given_up_by_its_id_and_no_other_changes() {
    each(|lab| {
        let mut jobs = lab.open();
        let first = add(&mut jobs, "work", "first", "0", "1", "");
        let other = add(&mut jobs, "work", "other", "0", "3", "key");
        let later = add(&mut jobs, "work", "later", "100", "2", "");
        let fail = |jobs: &mut Jobs, name: &str, id: &str| {
            run(jobs, &["queue.failWaiting", name, id]).unwrap()[0] == "1"
        };
        assert!(!fail(&mut jobs, "elsewhere", &other));
        for id in [&other, &later] {
            assert!(fail(&mut jobs, "work", id));
            assert!(!fail(&mut jobs, "work", id));
        }
        let ids = ask(&mut jobs, "queue.failedIds work 0 100").unwrap();
        assert_eq!(ids, [other.as_str(), &later]);
        let seen = run(&mut jobs, &["queue.inspectFailed", "work", &other]);
        assert_eq!(seen.unwrap(), ["other", "3"]);
        // The key stays taken, and a run again starts afresh.
        assert_eq!(add(&mut jobs, "work", "other", "0", "3", "key"), other);
        run(&mut jobs, &["queue.retryFailed", "work", &other]).unwrap();
        let held = ask(&mut jobs, "queue.reserve work 60").unwrap();
        assert_eq!((&held[0], held[2].as_str()), (&first, "1"));
        let held = ask(&mut jobs, "queue.reserve work 60").unwrap();
        assert_eq!((&held[0], held[2].as_str()), (&other, "1"));
        // A worker keeps the job that it holds.
        assert!(!fail(&mut jobs, "work", &first) && !fail(&mut jobs, "work", &other));
        let done = run(&mut jobs, &["queue.ack", &other, &held[3]]);
        assert_eq!(done.unwrap(), ["1"]);
        // Of many who ask at once, workers included, one gets it.
        let last = add(&mut jobs, "rush", "last", "0", "1", "");
        let got = race(lab, |jobs, turn| {
            let line = format!("queue.failWaiting rush {last}");
            let fields = if turn % 2 == 0 {
                line.as_str()
            } else {
                "queue.reserve rush 60"
            };
            let fields: Vec<_> = fields.split(' ').collect();
            matches!(patient(jobs, &fields), Ok(reply) if reply[0] != "0")
        });
        assert_eq!(got.iter().filter(|won| **won).count(), 1);
    });
}

#[test]
fn a_long_queue_is_cleared_in_bounded_steps() {
    each(|lab| {
        let mut jobs = lab.open();
        add(&mut jobs, "work", "x", "0", "3", "");
        let (rows, now) = match lab.kind {
            Kind::File(_) | Kind::Redis(_) => (
                "WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i+1 FROM n WHERE i<1500)",
                "0",
            ),
            Kind::Server(_) => ("WITH n AS (SELECT generate_series(1,1500))", "now()"),
        };
        lab.sql(&format!(
            "{rows} INSERT INTO jobs(name,payload,available_at,max_attempts) SELECT 'work','x',{now},3 FROM n"
        ));
        for expected in ["1000", "501", "0"] {
            assert_eq!(ask(&mut jobs, "queue.clear work").unwrap(), [expected]);
        }
    });
}

#[test]
fn many_workers_each_get_their_own_jobs() {
    each(|lab| {
        let mut jobs = lab.open();
        let ids: HashSet<_> = (0..80)
            .map(|n| add(&mut jobs, "work", &n.to_string(), "0", "1", ""))
            .collect();
        assert_eq!(ids.len(), 80);
        let taken = race(lab, |jobs, _| {
            let mut mine = vec![];
            // A row that another worker holds right now is passed over.
            while mine.len() < 80 && ask(jobs, "queue.waiting work").unwrap()[0] != "0" {
                if let Ok(job) = ask(jobs, "queue.reserve work 60") {
                    let done = patient(jobs, &["queue.ack", &job[0], &job[3]]);
                    assert_eq!(done.unwrap(), ["1"]);
                    mine.push(job[0].clone());
                }
            }
            mine
        });
        let all: Vec<_> = taken.into_iter().flatten().collect();
        assert_eq!(all.len(), 80);
        assert_eq!(all.into_iter().collect::<HashSet<_>>(), ids);
    });
}

#[test]
fn a_stop_retires_workers_and_schedulers() {
    each(|lab| {
        let mut jobs = lab.open();
        assert_eq!(ask(&mut jobs, "queue.generation work").unwrap(), ["0"]);
        assert_eq!(ask(&mut jobs, "queue.poll work 60 0"), Err("empty"));
        assert_eq!(ask(&mut jobs, "queue.resume work").unwrap(), ["0"]);
        add(&mut jobs, "work", "x", "0", "3", "");
        assert_eq!(ask(&mut jobs, "queue.stop work").unwrap(), ["1"]);
        assert_eq!(ask(&mut jobs, "queue.stop work").unwrap(), ["0"]);
        for line in [
            "queue.poll work 60 0",
            "queue.poll work 60 1",
            "queue.tick work task data 60 3 1",
        ] {
            assert_eq!(ask(&mut jobs, line), Err("stopped"), "{line}");
        }
        // Direct calls stay possible.
        assert!(ask(&mut jobs, "queue.schedule work task data 60 3").is_ok());
        assert_eq!(ask(&mut jobs, "queue.resume work").unwrap(), ["1"]);
        assert_eq!(ask(&mut jobs, "queue.poll work 60 1"), Err("stopped"));
        assert_eq!(ask(&mut jobs, "queue.generation work").unwrap(), ["2"]);
        assert!(ask(&mut jobs, "queue.poll work 60 2").is_ok());
        // Another queue goes on.
        assert_eq!(ask(&mut jobs, "queue.poll other 60 0"), Err("empty"));
        // A claim from a second queue can depend on the first one.
        add(&mut jobs, "lane", "x", "0", "3", "");
        for line in ["queue.poll lane 60 0 work", "queue.poll lane 60 1 work"] {
            assert_eq!(ask(&mut jobs, line), Err("stopped"), "{line}");
        }
        assert!(ask(&mut jobs, "queue.poll lane 60 2 work").is_ok());
        assert_eq!(ask(&mut jobs, "queue.poll lane 60 2 work"), Err("empty"));
        ask(&mut jobs, "queue.stop work").unwrap();
        let line = "queue.poll lane 60 2 work";
        assert_eq!(ask(&mut jobs, line), Err("stopped"));
        assert_eq!(ask(&mut jobs, "queue.poll lane 60 2 Work"), Err("input"));
    });
}

#[test]
fn no_claim_succeeds_after_a_stop_has_returned() {
    each(|lab| {
        let mut jobs = lab.open();
        for turn in 0..20 {
            // The first stop of this queue, which has no control record yet.
            let name = format!("work-{turn}");
            for _ in 0..60 {
                add(&mut jobs, &name, "x", "0", "3", "");
            }
            let counts = race(lab, |jobs, index| {
                if index == 0 {
                    pause(2);
                    assert_eq!(patient(jobs, &["queue.stop", &name]).unwrap(), ["1"]);
                    let seen = patient(jobs, &["queue.waiting", &name]).unwrap();
                    return seen[2].parse().unwrap();
                }
                // Without the clock a stop that failed would leave the others
                // here for ever, and nobody would see why it failed.
                let end = Instant::now() + Duration::from_secs(45);
                let mut count = 0;
                while Instant::now() < end {
                    match run(jobs, &["queue.poll", &name, "60", "0"]) {
                        Ok(_) => count += 1,
                        Err("empty" | "storage" | "unavailable") => pause(1),
                        Err(code) => {
                            assert_eq!(code, "stopped");
                            return count;
                        }
                    }
                }
                panic!("no stop was seen")
            });
            // Every claim was there to be seen when the stop returned.
            assert_eq!(counts[0], counts[1..].iter().sum::<i32>());
        }
    });
}

#[test]
fn an_interval_queues_one_job_at_a_time() {
    each(|lab| {
        let mut jobs = lab.open();
        let line = "queue.schedule work task data 1 1";
        let replies = race(lab, |jobs, _| ask(jobs, line));
        assert_eq!(replies.iter().filter(|r| r.is_ok()).count(), 1);
        assert_eq!(replies.iter().filter(|r| **r == Err("skipped")).count(), 7);
        pause(1100);
        // Due, but the last job is still there, and then it has failed.
        assert_eq!(ask(&mut jobs, line), Err("skipped"));
        let held = ask(&mut jobs, "queue.reserve work 60").unwrap();
        run(&mut jobs, &["queue.retry", &held[0], &held[3], "0"]).unwrap();
        assert_eq!(ask(&mut jobs, line), Err("skipped"));
        run(&mut jobs, &["queue.forgetFailed", "work", &held[0]]).unwrap();
        assert!(ask(&mut jobs, line).is_ok());
        assert!(ask(&mut jobs, "queue.schedule work other data 60 1").is_ok());
        assert!(ask(&mut jobs, "queue.schedule else task data 60 1").is_ok());
    });
}

/// A task whose cursor is some minutes back, that cursor, and the last whole
/// minute.
fn behind(jobs: &mut Jobs, task: &str) -> (String, i64) {
    ask(jobs, &format!("queue.cronState work {task}")).unwrap();
    jobs.0.rewind(300_000);
    let state = ask(jobs, &format!("queue.cronState work {task}")).unwrap();
    let now: i64 = state[0].parse().unwrap();
    assert!((299_000..370_000).contains(&(now - state[1].parse::<i64>().unwrap())));
    assert_eq!(state[2], "0");
    (state[1].clone(), now - now % 60_000)
}

#[test]
fn an_interval_says_when_it_is_over() {
    each(|lab| {
        let mut jobs = lab.open();
        let asked = "queue.intervalEnd work task";
        assert_eq!(ask(&mut jobs, asked), Err("missing"));
        let now = |jobs: &mut Jobs| ask(jobs, "queue.now").unwrap()[0].parse::<i64>().unwrap();
        let from = now(&mut jobs);
        ask(&mut jobs, "queue.schedule work task data 60 3").unwrap();
        let end: i64 = ask(&mut jobs, asked).unwrap()[0].parse().unwrap();
        assert!((from + 59_000..=now(&mut jobs) + 60_001).contains(&end));
        // It only looks, and only at this task.
        assert_eq!(ask(&mut jobs, asked).unwrap(), [end.to_string()]);
        assert_eq!(ask(&mut jobs, "queue.waiting work").unwrap()[0], "1");
        for other in [
            "queue.intervalEnd work other",
            "queue.intervalEnd other task",
        ] {
            assert_eq!(ask(&mut jobs, other), Err("missing"));
        }
        assert_eq!(ask(&mut jobs, "queue.intervalEnd bad_ task"), Err("input"));
    });
}

#[test]
fn a_cron_tick_queues_one_job_for_all_servers() {
    each(|lab| {
        let mut jobs = lab.open();
        // Nothing from before the first call is ever due.
        let state = ask(&mut jobs, "queue.cronState work task").unwrap();
        let start: i64 = state[1].parse().unwrap();
        assert!((start..start + 2000).contains(&state[0].parse().unwrap()));
        let (cursor, tick) = behind(&mut jobs, "task");
        let fire = |cursor: &str, tick: i64, overlap: &str| {
            format!("queue.cronFire work task data 1 {cursor} {tick} {overlap}")
        };
        // Not a whole minute, not after the cursor, or in the future.
        for (cursor, at) in [
            (cursor.as_str(), tick + 1),
            (&tick.to_string(), tick),
            (&cursor, tick + 120_000),
        ] {
            assert_eq!(ask(&mut jobs, &fire(cursor, at, "0")), Err("input"));
        }
        assert_eq!(ask(&mut jobs, &fire("1", tick, "0")), Err("skipped"));
        let unknown = format!("queue.cronFire work unknown data 1 {cursor} {tick} 0");
        assert_eq!(ask(&mut jobs, &unknown), Err("skipped"));
        let line = fire(&cursor, tick - 60_000, "0");
        let replies = race(lab, |jobs, _| ask(jobs, &line));
        assert_eq!(replies.iter().filter(|r| r.is_ok()).count(), 1);
        assert_eq!(replies.iter().filter(|r| **r == Err("skipped")).count(), 7);
        assert_eq!(
            ask(&mut jobs, "queue.waiting work").unwrap(),
            ["1", "0", "0"]
        );
        // That job still waits: the next tick is used without a second one.
        let cursor = (tick - 60_000).to_string();
        assert_eq!(ask(&mut jobs, &fire(&cursor, tick, "0")), Err("overlap"));
        let state = ask(&mut jobs, "queue.cronState work task").unwrap();
        assert_eq!(state[1], tick.to_string());
        assert_eq!(
            ask(&mut jobs, "queue.waiting work").unwrap(),
            ["1", "0", "0"]
        );
        // A failed one is not in the way, and `overlap` allows two.
        let held = ask(&mut jobs, "queue.reserve work 60").unwrap();
        run(&mut jobs, &["queue.retry", &held[0], &held[3], "0"]).unwrap();
        let (cursor, tick) = behind(&mut jobs, "task");
        assert!(ask(&mut jobs, &fire(&cursor, tick, "0")).is_ok());
        let (cursor, tick) = behind(&mut jobs, "task");
        assert!(ask(&mut jobs, &fire(&cursor, tick, "1")).is_ok());
        assert_eq!(
            ask(&mut jobs, "queue.waiting work").unwrap(),
            ["2", "0", "0"]
        );
        // A stopped queue keeps the tick for later.
        ask(&mut jobs, "queue.stop work").unwrap();
        let (cursor, tick) = behind(&mut jobs, "task");
        let late = fire(&cursor, tick, "1") + " 0";
        assert_eq!(ask(&mut jobs, &late), Err("stopped"));
        ask(&mut jobs, "queue.resume work").unwrap();
        let fresh = fire(&cursor, tick, "1") + " 2";
        assert!(ask(&mut jobs, &fresh).is_ok());
    });
}

#[test]
fn a_held_tick_is_offered_again_when_its_holder_dies() {
    each(|lab| {
        let mut jobs = lab.open();
        // A long hold: one of many gets it, and nobody passes it.
        let (cursor, tick) = behind(&mut jobs, "long");
        let line = format!("queue.cronHold work long {cursor} {tick} 60");
        let mut replies = race(lab, |jobs, _| ask(jobs, &line));
        replies.retain(|reply| *reply != Err("skipped"));
        assert_eq!(replies.len(), 1);
        assert_eq!(replies.remove(0).unwrap()[0].len(), 64);
        let state = ask(&mut jobs, "queue.cronState work long").unwrap();
        assert_eq!(state[1], cursor);
        assert!((30_000..=60_000).contains(&state[2].parse::<i64>().unwrap()));
        let fire = format!("queue.cronFire work long data 1 {cursor} {tick} 0");
        assert_eq!(ask(&mut jobs, &fire), Err("skipped"));
        // A short one ends by itself.
        let (cursor, tick) = behind(&mut jobs, "task");
        let line = format!("queue.cronHold work task {cursor} {tick} 1");
        let first = ask(&mut jobs, &line).unwrap().remove(0);
        pause(1100);
        let second = ask(&mut jobs, &line).unwrap().remove(0);
        assert_ne!(first, second);
        let done = |hold: &str, at: i64| format!("queue.cronDone work task {hold} {at}");
        assert_eq!(ask(&mut jobs, &done(&first, tick)).unwrap(), ["0"]);
        // A clock that is wrong cannot use up a tick of the future.
        assert_eq!(
            ask(&mut jobs, &done(&second, tick + 600_000)).unwrap(),
            ["0"]
        );
        pause(1100);
        // Late, but nobody took it, so the work counts.
        assert_eq!(ask(&mut jobs, &done(&second, tick)).unwrap(), ["1"]);
        assert_eq!(ask(&mut jobs, &done(&second, tick)).unwrap(), ["0"]);
        let state = ask(&mut jobs, "queue.cronState work task").unwrap();
        assert_eq!(state[1..], [tick.to_string(), "0".to_owned()]);
        assert_eq!(ask(&mut jobs, &line), Err("skipped"));
        ask(&mut jobs, "queue.stop work").unwrap();
        let (cursor, tick) = behind(&mut jobs, "task");
        let line = format!("queue.cronHold work task {cursor} {tick} 1 0");
        assert_eq!(ask(&mut jobs, &line), Err("stopped"));
    });
}

#[test]
fn malformed_fields_are_refused_by_every_store() {
    each(|lab| {
        let mut jobs = lab.open();
        let long = "k".repeat(257);
        let large = "é".repeat(32_769);
        for fields in [
            &["queue.enqueue", "work", "a\0b", "0", "1", ""][..],
            &["queue.enqueue", "work", "data", "0", "1", "a\0b"],
            &["queue.enqueue", "work", "data", "0", "1", &long],
            &["queue.enqueue", "work", &large, "0", "1", ""],
            &["queue.schedule", "work", "task", "a\0b", "1", "1"],
            &["queue.waiting", "bad--name"],
            &["queue.waitingIds", "work", "0", "101"],
            &["queue.waitingIds", "work", "-1", "1"],
            &["queue.inspectWaiting", "work", "0"],
            &["queue.failWaiting", "work", "0"],
            &["queue.clear", "Work"],
            &["queue.cronState", "work", "bad task"],
            &[
                "queue.cronFire",
                "work",
                "task",
                "data",
                "1",
                "0",
                "60000",
                "2",
            ],
            &["queue.cronHold", "work", "task", "0", "60000", "0"],
            &["queue.cronDone", "work", "task", "hold", "59999"],
        ] {
            assert_eq!(run(&mut jobs, fields), Err("input"), "{:?}", fields[0]);
        }
        for fields in [
            &["queue.now", "x"][..],
            &["queue.waiting"],
            &["queue.cronState", "work"],
            &[
                "queue.cronHold",
                "work",
                "task",
                "0",
                "60000",
                "1",
                "1",
                "1",
            ],
            &["queue.unknown", "work"],
            &["other.now"],
        ] {
            assert_eq!(run(&mut jobs, fields), Err("operation"), "{fields:?}");
        }
        // What an SQL or a script would read as its own text stays text.
        let text = "'); DROP TABLE jobs; -- $1 {ks} \\ \r\n*1";
        let id = add(&mut jobs, "work", text, "0", "1", text);
        let seen = run(&mut jobs, &["queue.inspectWaiting", "work", &id]).unwrap();
        assert_eq!(seen[0], text);
    });
}

#[test]
fn a_store_is_brought_up_to_date_once_and_works_beside_a_newer_program() {
    each(|lab| {
        race(lab, |jobs, _| add(jobs, "work", "x", "0", "1", ""));
        let (newer, other) = match lab.kind {
            Kind::File(_) => ("PRAGMA user_version=99", "PRAGMA application_id=7"),
            Kind::Server(_) => ("UPDATE meta SET step=99", "UPDATE meta SET format=99"),
            Kind::Redis(_) => {
                let mut jobs = lab.open();
                let format = |text: &str| {
                    let row = ["format", text].map(String::from);
                    lab.mirror().ask("HSET", "meta", &row);
                };
                // The first connection of each looks.
                format("99");
                assert_eq!(ask(&mut jobs, "queue.waiting work"), Err("store_format"));
                format("1");
                assert_eq!(
                    ask(&mut jobs, "queue.waiting work").unwrap(),
                    ["8", "0", "0"]
                );
                return;
            }
        };
        lab.sql(newer);
        let mut jobs = lab.open();
        assert_eq!(
            ask(&mut jobs, "queue.waiting work").unwrap(),
            ["8", "0", "0"]
        );
        lab.sql(other);
        let refused = match lab.kind {
            Kind::File(_) => "storage",
            _ => "store_format",
        };
        assert_eq!(Jobs::open_with(lab.place()).err(), Some(refused));
    });
}

/// The file of a provider from before the steps, which made two of its tables
/// on first use.
#[test]
fn an_older_file_keeps_its_jobs() {
    let lab = Lab::file("jobs");
    drop(lab.open());
    lab.sql(
        "DROP TABLE crons; DROP TABLE schedules; PRAGMA user_version=0;
        INSERT INTO queue_controls VALUES ('work', 4, 0);
        INSERT INTO jobs(name,payload,available_at,max_attempts) VALUES ('work','kept',0,2);",
    );
    let mut jobs = lab.open();
    assert_eq!(ask(&mut jobs, "queue.generation work").unwrap(), ["4"]);
    assert_eq!(ask(&mut jobs, "queue.poll work 60 4").unwrap()[1], "kept");
    assert!(ask(&mut jobs, "queue.cronState work task").is_ok());
}

#[test]
fn a_server_must_be_safe_to_reach() {
    let open = |url: &str, name: Option<&str>| {
        Jobs::open_with(Place {
            url: url.to_owned(),
            ca: None,
            name: name.map(str::to_owned),
            private: false,
        })
        .err()
    };
    for url in [
        "postgresql://u:p@db.example.org/app",
        "postgresql://u:p@ss@127.0.0.1/app",
        "postgresql://",
    ] {
        assert_eq!(open(url, None), Some("configuration"), "{url}");
    }
    for name in ["", "Shop", "a_b", "x\";DROP", &"x".repeat(33)] {
        let url = "postgresql://u:p@127.0.0.1:9/app";
        assert_eq!(open(url, Some(name)), Some("configuration"), "{name}");
    }
    assert_eq!(open("/tmp/jobs.db", Some("shop")), Some("configuration"));
    assert_eq!(
        open("mysql://u:p@127.0.0.1/app", None),
        Some("configuration")
    );
}

#[test]
fn the_queue_has_its_own_role_and_options() {
    let open = |text: &str| crate::Services::open(serde_json::from_str(text).unwrap()).err();
    let queue = "postgresql://u:one@127.0.0.1:9/app";
    for text in [
        r#"{"jobsCa":"/ca.pem"}"#.to_owned(),
        r#"{"jobsName":"shop"}"#.to_owned(),
        // The same role in the same database, written in another way.
        format!(
            r#"{{"jobs":"{queue}","database":"postgres://u:two@127.0.0.1:9/app?sslmode=disable"}}"#
        ),
    ] {
        assert_eq!(open(&text), Some("configuration"), "{text}");
    }
    let own = format!(r#"{{"jobs":"{queue}","database":"postgresql://v:one@127.0.0.1:9/app"}}"#);
    assert_eq!(open(&own), Some("unavailable"));
}

#[test]
fn a_schema_of_somebody_else_is_left_alone() {
    let Some(lab) = Lab::server("jobs") else {
        return;
    };
    lab.sql(&format!(
        "CREATE SCHEMA {0}; CREATE TABLE {0}.jobs (id int);",
        lab.schema()
    ));
    assert_eq!(Jobs::open_with(lab.place()).err(), Some("storage"));
}

#[test]
fn a_role_without_rights_is_told_so() {
    let Some(lab) = Lab::server("jobs") else {
        return;
    };
    let (role, schema) = (format!("r{}", lab.name), lab.schema());
    lab.sql(&format!("CREATE ROLE {role} LOGIN PASSWORD 'fixture'"));
    let open = || Jobs::open_with(lab.place_of(&role));
    let refused = open().err();
    // Of somebody else. Tables must not end up in another place, such as the
    // temporary ones, which are gone with the connection.
    lab.sql(&format!("CREATE SCHEMA {schema}"));
    let hidden = open().err();
    drop(lab.open());
    let foreign = open().err();
    lab.sql(&format!(
        "DROP SCHEMA {schema} CASCADE; CREATE SCHEMA {schema} AUTHORIZATION {role}"
    ));
    let allowed = open().map(|mut jobs| ask(&mut jobs, "queue.waiting work"));
    lab.sql(&format!("DROP OWNED BY {role} CASCADE; DROP ROLE {role}"));
    assert_eq!([refused, hidden, foreign], [Some("store_schema"); 3]);
    assert_eq!(allowed.unwrap().unwrap(), ["0", "0", "0"]);
}

#[test]
fn a_lost_connection_is_made_again() {
    let Some(lab) = Lab::server("jobs") else {
        return;
    };
    let mut jobs = lab.open();
    add(&mut jobs, "work", "x", "0", "1", "");
    let end = format!(
        "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE application_name='{}'",
        lab.schema()
    );
    lab.sql(&end);
    pause(1100);
    assert_eq!(
        ask(&mut jobs, "queue.waiting work").unwrap(),
        ["1", "0", "0"]
    );
    // Right after an answer the outcome is unknown, so nothing is repeated.
    lab.sql(&end);
    pause(100);
    assert_eq!(ask(&mut jobs, "queue.stop work"), Err("unavailable"));
    assert_eq!(ask(&mut jobs, "queue.stop work").unwrap(), ["1"]);
}

/// After a failover a server can be read-only for a while, and a session
/// keeps what it was told at its start.
#[test]
fn a_read_only_session_is_not_used_again() {
    let Some(lab) = Lab::server("jobs") else {
        return;
    };
    let (role, schema) = (format!("r{}", lab.name), lab.schema());
    lab.sql(&format!(
        "CREATE ROLE {role} LOGIN PASSWORD 'fixture'; CREATE SCHEMA {schema} AUTHORIZATION {role}"
    ));
    let mut jobs = Jobs::open_with(lab.place_of(&role)).unwrap();
    lab.sql(&format!(
        "ALTER ROLE {role} SET default_transaction_read_only = on;
         SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE usename='{role}'"
    ));
    pause(1100);
    let line = "queue.stop work";
    let refused = ask(&mut jobs, line);
    lab.sql(&format!(
        "ALTER ROLE {role} RESET default_transaction_read_only"
    ));
    let done = ask(&mut jobs, line);
    drop(jobs);
    lab.sql(&format!("DROP OWNED BY {role} CASCADE; DROP ROLE {role}"));
    assert_eq!(refused, Err("unavailable"));
    assert_eq!(done.unwrap(), ["1"]);
}
