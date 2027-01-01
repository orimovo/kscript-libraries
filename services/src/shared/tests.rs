//! What every store promises, checked on each one there is, see lab.rs.
use super::*;
use crate::lab::{self, Kind, Lab};
use std::sync::atomic::{AtomicUsize, Ordering};

impl Lab {
    fn settings(&self, mut limits: serde_json::Value) -> Config {
        match &self.kind {
            Kind::File(path) => limits["path"] = path.to_str().unwrap().into(),
            Kind::Server(url) | Kind::Redis(url) => {
                limits["url"] = url.as_str().into();
                limits["name"] = self.name.as_str().into();
                if let Some(ca) = self.authority() {
                    limits["ca"] = ca.into();
                }
            }
        }
        serde_json::from_value(limits).unwrap()
    }

    fn shared(&self, limits: serde_json::Value) -> Shared {
        Shared::open(self.settings(limits)).unwrap()
    }

    /// Everything the store counts must be what its tables hold.
    fn counted(&self) -> [i64; 4] {
        let real = [
            "SELECT count(*) FROM entries",
            "SELECT CAST(coalesce(sum(bytes),0) AS bigint) FROM entries",
            "SELECT count(*) FROM locks",
            "SELECT count(*) FROM limits",
        ]
        .map(|sql| self.number(sql));
        let kept = match &self.kind {
            Kind::File(_) | Kind::Redis(_) => [
                "SELECT entries FROM totals",
                "SELECT bytes FROM totals",
                "SELECT locks FROM totals",
                "SELECT limits FROM totals",
            ],
            Kind::Server(_) => [
                "SELECT items FROM totals WHERE kind='entries'",
                "SELECT bytes FROM totals WHERE kind='entries'",
                "SELECT items FROM totals WHERE kind='locks'",
                "SELECT items FROM totals WHERE kind='limits'",
            ],
        };
        assert_eq!(kept.map(|sql| self.number(sql)), real);
        real
    }
}

fn each(test: impl Fn(&Lab)) {
    lab::each("shared", test);
}

fn none() -> serde_json::Value {
    serde_json::json!({})
}

fn run(shared: &mut Shared, fields: &[&str]) -> Reply {
    let fields: Vec<String> = fields.iter().map(|f| f.to_string()).collect();
    shared.call(&fields)
}

/// The words of `line`.
fn ask(shared: &mut Shared, line: &str) -> Reply {
    run(shared, &line.split(' ').collect::<Vec<_>>())
}

fn pause(ms: u64) {
    thread::sleep(Duration::from_millis(ms));
}

#[test]
fn values_expire_and_add_keeps_the_winner() {
    each(|lab| {
        let mut s = lab.shared(none());
        assert_eq!(ask(&mut s, "shared.add k one 60000").unwrap(), ["one"]);
        assert_eq!(ask(&mut s, "shared.add k two 60000").unwrap(), ["one"]);
        ask(&mut s, "shared.put k three 2000").unwrap();
        assert_eq!(ask(&mut s, "shared.get k").unwrap(), ["three"]);
        pause(2100);
        assert!(ask(&mut s, "shared.get k").unwrap().is_empty());
        assert_eq!(ask(&mut s, "shared.forget k").unwrap(), ["0"]);
        assert_eq!(ask(&mut s, "shared.add k four 60000").unwrap(), ["four"]);
        assert_eq!(ask(&mut s, "shared.forget k").unwrap(), ["1"]);
        assert!(ask(&mut s, "shared.get k").unwrap().is_empty());
        lab.counted();
    });
}

/// The value of a rival can end at any point of an `add`. Whoever is told that
/// its own value counts must have stored it, or two callers win. A busy store
/// may refuse a call, which says nothing about who won.
#[test]
fn a_group_lists_only_its_live_keys() {
    each(|lab| {
        let mut s = lab.shared(none());
        let put = |s: &mut Shared, key: &str, ttl: &str, group: &str| {
            run(s, &["shared.put", key, "v", ttl, group]).unwrap()
        };
        let keys = |s: &mut Shared, group: &str, after: &str, limit: &str| {
            run(s, &["shared.keys", group, after, limit]).unwrap()
        };
        for key in ["b", "a", "a b", "c"] {
            put(&mut s, key, "60000", "books");
        }
        put(&mut s, "d", "60000", "book");
        put(&mut s, "soon", "1000", "books");
        ask(&mut s, "shared.put hidden v 60000").unwrap();
        let all = ["a", "a b", "b", "c", "soon"];
        assert_eq!(keys(&mut s, "books", "", "10"), all);
        assert_eq!(keys(&mut s, "books", "a", "2"), ["a b", "b"]);
        assert_eq!(keys(&mut s, "book", "", "10"), ["d"]);
        assert!(keys(&mut s, "boo", "", "10").is_empty());
        pause(1100);
        // Ended, forgotten and written again without a group: listed no more.
        ask(&mut s, "shared.forget a").unwrap();
        ask(&mut s, "shared.put b other 60000").unwrap();
        // A value that won keeps its own group, here none.
        run(&mut s, &["shared.add", "hidden", "w", "60000", "books"]).unwrap();
        assert_eq!(keys(&mut s, "books", "", "10"), ["a b", "c"]);
        put(&mut s, "c", "60000", "book");
        assert_eq!(keys(&mut s, "books", "", "10"), ["a b"]);
        assert_eq!(keys(&mut s, "book", "", "10"), ["c", "d"]);
        for frame in [
            &["shared.put", "k", "v", "60000", ""][..],
            &["shared.put", "k\0", "v", "60000", "g"],
            &["shared.put", "k", "v", "60000", "g", "h"],
            &["shared.keys", "", "", "10"],
            &["shared.keys", "g", "", "0"],
            &["shared.keys", "g", "", "1001"],
        ] {
            assert!(run(&mut s, frame).is_err(), "{frame:?}");
        }
        lab.counted();
    });
}

#[test]
fn a_listed_key_counts_toward_the_bytes_and_goes_with_its_value() {
    each(|lab| {
        let mut s = lab.shared(serde_json::json!({"maxBytes": 20}));
        run(&mut s, &["shared.put", "first", "12345", "50000", "g"]).unwrap();
        // Five bytes of value and six of names each: the first one has to go.
        run(&mut s, &["shared.put", "other", "12345", "60000", "g"]).unwrap();
        let listed = run(&mut s, &["shared.keys", "g", "", "10"]).unwrap();
        assert_eq!(listed, ["other"]);
        assert_eq!(lab.counted()[..2], [1, 11]);
    });
}

#[test]
fn an_add_that_wins_is_stored() {
    each(|lab| {
        let mut s = lab.shared(none());
        let end = Instant::now() + Duration::from_secs(3);
        let mut lost = 0;
        std::thread::scope(|scope| {
            for ttl in [1, 2, 3] {
                let mut rival = lab.shared(none());
                scope.spawn(move || {
                    while Instant::now() < end {
                        let _ = ask(&mut rival, &format!("shared.add k rival {ttl}"));
                    }
                });
            }
            while Instant::now() < end {
                if ask(&mut s, "shared.add k mine 60000") == Ok(vec!["mine".into()])
                    && let Ok(found) = ask(&mut s, "shared.get k")
                {
                    lost += i32::from(found != ["mine"]);
                    let _ = ask(&mut s, "shared.forget k");
                }
            }
        });
        assert_eq!(lost, 0);
    });
}

#[test]
fn a_value_stays_as_it_is() {
    each(|lab| {
        let mut s = lab.shared(none());
        let large = "é".repeat(MAX_VALUE / 2);
        for text in ["", "\0a\r\n", "'); DROP TABLE entries; -- $1 雪", &large] {
            let put = run(&mut s, &["shared.put", "k", text, "60000"]).unwrap();
            assert!(put == [text]);
            assert!(ask(&mut s, "shared.get k").unwrap() == [text]);
        }
        assert_eq!(lab.counted()[..2], [1, MAX_VALUE as i64]);
    });
}

#[test]
fn entry_and_byte_limits_evict_the_soonest_to_expire() {
    each(|lab| {
        let mut s = lab.shared(serde_json::json!({"maxEntries": 3, "maxBytes": 10}));
        for (name, ttl) in [("late", "90000"), ("soon", "10000"), ("mid", "50000")] {
            run(&mut s, &["shared.put", name, "aa", ttl]).unwrap();
        }
        ask(&mut s, "shared.put new aa 40000").unwrap();
        assert!(ask(&mut s, "shared.get soon").unwrap().is_empty());
        assert_eq!(ask(&mut s, "shared.get new").unwrap(), ["aa"]);
        ask(&mut s, "shared.put big aaaaaaaa 60000").unwrap();
        assert_eq!(ask(&mut s, "shared.get late").unwrap(), ["aa"]);
        assert!(ask(&mut s, "shared.get mid").unwrap().is_empty());
        assert_eq!(lab.counted()[1], 10);
        let huge = ask(&mut s, "shared.put huge aaaaaaaaaaa 1000");
        assert_eq!(huge, Err("limit"));
        // A refused value leaves the one before in place.
        let huge = ask(&mut s, "shared.put late aaaaaaaaaaa 1000");
        assert_eq!(huge, Err("limit"));
        assert_eq!(ask(&mut s, "shared.get late").unwrap(), ["aa"]);
    });
}

#[test]
fn leases_exclude_expire_and_fence_writes() {
    each(|lab| {
        let mut s = lab.shared(none());
        let mut other = lab.shared(none());
        let old = ask(&mut s, "shared.lock job 60000 0").unwrap();
        assert_eq!(ask(&mut other, "shared.lock job 60000 0"), Err("busy"));
        let extend = |s: &mut Shared, lease: &str, ttl: &str| {
            run(s, &["shared.extend", "job", lease, ttl]).unwrap()
        };
        let save = |s: &mut Shared, lease: &str, data: &str| {
            run(s, &["shared.save", "job", lease, "k", data, "60000"]).unwrap()
        };
        let unlock =
            |s: &mut Shared, lease: &str| run(s, &["shared.unlock", "job", lease]).unwrap();
        assert_eq!(extend(&mut s, &old[0], "60"), ["1"]);
        let new = ask(&mut other, "shared.lock job 60000 2000").unwrap();
        assert_ne!(old[0], new[0]);
        assert_eq!(save(&mut s, &old[0], "stale"), ["0"]);
        assert!(ask(&mut s, "shared.get k").unwrap().is_empty());
        assert_eq!(unlock(&mut s, &old[0]), ["0"]);
        assert_eq!(extend(&mut s, &old[0], "1000"), ["0"]);
        assert_eq!(extend(&mut s, &new[0], "60000"), ["1"]);
        assert_eq!(save(&mut s, &new[0], "fresh"), ["1"]);
        assert_eq!(ask(&mut s, "shared.get k").unwrap(), ["fresh"]);
        // Neither the key nor the lease is stored.
        for (word, rows) in [(digest(&new[0]), 1), (new[0].clone(), 0)] {
            let sql = format!("SELECT count(*) FROM locks WHERE token='{word}' AND key<>'job'");
            assert_eq!(lab.number(&sql), rows);
        }
        assert_eq!(unlock(&mut s, &new[0]), ["1"]);
        assert_eq!(lab.counted()[2], 0);
    });
}

#[test]
fn a_lease_can_be_ended_by_name_and_a_value_tells_its_time() {
    each(|lab| {
        let mut s = lab.shared(none());
        assert_eq!(ask(&mut s, "shared.free job").unwrap(), ["0"]);
        let held = ask(&mut s, "shared.lock job 86400000 0").unwrap();
        assert_eq!(ask(&mut s, "shared.lock job 86400001 0"), Err("input"));
        assert_eq!(ask(&mut s, "shared.free job").unwrap(), ["1"]);
        assert_eq!(
            run(&mut s, &["shared.unlock", "job", &held[0]]).unwrap(),
            ["0"]
        );
        assert!(ask(&mut s, "shared.lock job 1000 0").is_ok());
        assert!(ask(&mut s, "shared.timeLeft k").unwrap().is_empty());
        ask(&mut s, "shared.put k v 60000").unwrap();
        let left: i64 = ask(&mut s, "shared.timeLeft k").unwrap()[0]
            .parse()
            .unwrap();
        assert!(left > 50_000 && left <= 60_000);
        assert_eq!(lab.counted()[2], 1);
    });
}

#[test]
fn one_of_many_gets_a_lock_or_adds_a_value() {
    each(|lab| {
        let holders = AtomicUsize::new(0);
        let open = || lab.shared(none());
        let started = Instant::now();
        lab::race(open, |s, _| {
            for _ in 0..5 {
                // Waiting polls and is not first come, first served, so a
                // caller can be passed over for the whole of its wait. It is
                // told busy then and not before, and asks again.
                let lease = loop {
                    let asked = Instant::now();
                    match ask(s, "shared.lock counter 5000 2000") {
                        Ok(lease) => break lease,
                        Err(error) => {
                            assert_eq!(error, "busy");
                            assert!(asked.elapsed() >= Duration::from_secs(2));
                        }
                    }
                    assert!(started.elapsed() < Duration::from_secs(60), "no turn");
                };
                assert_eq!(holders.fetch_add(1, Ordering::SeqCst), 0);
                let count = ask(s, "shared.get count").unwrap();
                let count = count.first().map_or(0, |n| n.parse::<i32>().unwrap()) + 1;
                let count = count.to_string();
                let save = [
                    "shared.save",
                    "counter",
                    &lease[0],
                    "count",
                    &count,
                    "60000",
                ];
                assert_eq!(run(s, &save).unwrap(), ["1"]);
                holders.fetch_sub(1, Ordering::SeqCst);
                let free = run(s, &["shared.unlock", "counter", &lease[0]]);
                assert_eq!(free.unwrap(), ["1"]);
            }
        });
        assert_eq!(lab.counted()[..3], [1, 2, 0]);
        let values = lab::race(open, |s, index| {
            (0..40)
                .map(|n| ask(s, &format!("shared.add winner{n} {index} 60000")).unwrap())
                .collect::<Vec<_>>()
        });
        let mut s = open();
        assert_eq!(ask(&mut s, "shared.get count").unwrap(), ["40"]);
        assert!(values.iter().all(|list| *list == values[0]));
        assert_eq!(lab.counted()[..3], [41, 42, 0]);
    });
}

/// A save that began in time ends before anybody else gets the lock, even if
/// the lease runs out while the save waits.
#[test]
fn a_save_keeps_the_lock_until_it_is_stored() {
    let Some(lab) = Lab::server("shared") else {
        return;
    };
    let mut s = lab.shared(none());
    ask(&mut s, "shared.put k before 60000").unwrap();
    let mut blocker = lab.client();
    let mut held = blocker.transaction().unwrap();
    held.query("SELECT 1 FROM entries FOR UPDATE", &[]).unwrap();
    // Last, so that a slow connection does not use up the lease.
    let lease = ask(&mut s, "shared.lock job 500 0").unwrap();
    let locked = AtomicUsize::new(0);
    thread::scope(|scope| {
        let save = scope.spawn(|| {
            let save = ["shared.save", "job", &lease[0], "k", "after", "60000"];
            run(&mut s, &save)
        });
        let next = scope.spawn(|| {
            pause(600);
            let mut other = lab.shared(none());
            let lease = ask(&mut other, "shared.lock job 60000 2000");
            locked.store(1, Ordering::SeqCst);
            assert!(lease.is_ok());
            ask(&mut other, "shared.get k")
        });
        // A write waits for a lock for 2 seconds at most, also on a slow machine.
        pause(1000);
        assert_eq!(locked.load(Ordering::SeqCst), 0);
        held.commit().unwrap();
        assert_eq!(save.join().unwrap().unwrap(), ["1"]);
        assert_eq!(next.join().unwrap().unwrap(), ["after"]);
    });
}

/// Writes that evict, expire and remove the same few keys on all sides.
#[test]
fn a_full_cache_keeps_its_bounds_under_many_writers() {
    each(|lab| {
        let limits = || serde_json::json!({"maxEntries": 10, "maxBytes": 200, "maxKeys": 6});
        let open = || lab.shared(limits());
        lab::race(open, |s, index| {
            for turn in 0..25 {
                let key = (index * 7 + turn * 3) % 30;
                let data = "v".repeat(1 + (turn * 5 + index) % 40);
                let ttl = 1 + key * 20;
                // Others may use up the room that a write just made.
                match ask(s, &format!("shared.put {key} {data} {ttl}")) {
                    Ok(_) | Err("limit") => {}
                    Err(code) => panic!("{code}"),
                }
                ask(s, &format!("shared.forget {}", key + 1)).unwrap();
                ask(s, &format!("shared.take {key} 5 30 1")).unwrap();
                ask(s, &format!("shared.reset {}", key + 1)).unwrap();
                let _ = ask(s, &format!("shared.lock {key} 20 0"));
            }
        });
        let [entries, bytes, locks, limits] = lab.counted();
        assert!(entries <= 10 && bytes <= 200 && locks <= 6 && limits <= 6);
    });
}

#[test]
fn concurrent_takes_never_exceed_the_limit() {
    each(|lab| {
        let allowed = lab::race(
            || lab.shared(none()),
            |s, _| {
                let take = |s: &mut Shared| ask(s, "shared.take ip 20 60000 1").unwrap();
                (0..10).filter(|_| take(s)[0] == "1").count()
            },
        );
        assert_eq!(allowed.iter().sum::<usize>(), 20);
    });
}

#[test]
fn windows_count_only_admitted_calls_and_reset() {
    each(|lab| {
        let mut s = lab.shared(none());
        let peek = "shared.peek k 3 60000";
        assert_eq!(ask(&mut s, peek).unwrap()[..2], ["1", "3"]);
        let take = "shared.take k 3 60000 2";
        assert_eq!(ask(&mut s, "shared.take k 3 60000 4").unwrap()[0], "0");
        assert_eq!(ask(&mut s, take).unwrap()[..2], ["1", "1"]);
        let refused = ask(&mut s, take).unwrap();
        assert_eq!(refused[..2], ["0", "1"]);
        let left: i64 = refused[2].parse().unwrap();
        assert!((50_000..=60_000).contains(&left));
        assert_eq!(ask(&mut s, peek).unwrap()[..2], ["1", "1"]);
        // Another window of the same key counts by itself.
        assert_eq!(
            ask(&mut s, "shared.take k 3 50000 1").unwrap()[..2],
            ["1", "2"]
        );
        assert_eq!(ask(&mut s, "shared.reset k").unwrap(), ["1"]);
        assert_eq!(ask(&mut s, "shared.reset k").unwrap(), ["0"]);
        assert_eq!(ask(&mut s, take).unwrap()[..2], ["1", "1"]);
        let short = "shared.take s 1 2000 1";
        assert_eq!(ask(&mut s, short).unwrap()[0], "1");
        assert_eq!(ask(&mut s, short).unwrap()[0], "0");
        pause(2100);
        assert_eq!(
            ask(&mut s, "shared.peek s 1 2000").unwrap(),
            ["1", "1", "2000"]
        );
        assert_eq!(ask(&mut s, short).unwrap(), ["1", "0", "2000"]);
        lab.counted();
    });
}

#[test]
fn full_lock_and_limit_tables_fail_closed() {
    each(|lab| {
        let mut s = lab.shared(serde_json::json!({"maxKeys": 1}));
        let held = ask(&mut s, "shared.lock a 60000 0").unwrap();
        assert_eq!(ask(&mut s, "shared.lock b 60000 0"), Err("busy"));
        let (a, b) = ("shared.take a 5 60000 1", "shared.take b 5 60000 1");
        assert_eq!(ask(&mut s, a).unwrap()[0], "1");
        assert_eq!(ask(&mut s, b).unwrap(), ["0", "0", "60000"]);
        assert_eq!(ask(&mut s, a).unwrap()[0], "1");
        // What has ended makes room. Both of `a` end at once now.
        let end = ["shared.extend", "a", &held[0], "1"];
        assert_eq!(run(&mut s, &end).unwrap(), ["1"]);
        assert_eq!(ask(&mut s, "shared.reset a").unwrap(), ["1"]);
        assert_eq!(ask(&mut s, "shared.take a 5 1 1").unwrap()[0], "1");
        pause(50);
        assert!(ask(&mut s, "shared.lock b 60000 0").is_ok());
        assert_eq!(ask(&mut s, b).unwrap()[..2], ["1", "4"]);
        assert_eq!(lab.counted()[2..], [1, 1]);
    });
}

#[test]
fn malformed_input_is_refused() {
    each(|lab| {
        let mut s = lab.shared(none());
        let long = "k".repeat(MAX_KEY_CHARS + 1);
        for fields in [
            vec!["shared.get", ""],
            vec!["shared.get", &long],
            vec!["shared.put", "k", "v", "0"],
            vec!["shared.put", "k", "v", "604800001"],
            vec!["shared.lock", "k", "86400001", "0"],
            vec!["shared.lock", "k", "1000", "2001"],
            vec!["shared.take", "k", "0", "1000", "1"],
            vec!["shared.take", "k", "1", "1000", "-1"],
            vec!["shared.take", "k", "01", "1000", "1"],
        ] {
            assert_eq!(run(&mut s, &fields), Err("input"), "{fields:?}");
        }
        assert_eq!(ask(&mut s, "shared.get"), Err("operation"));
        let value = "v".repeat(MAX_VALUE + 1);
        assert_eq!(
            run(&mut s, &["shared.put", "k", &value, "1000"]),
            Err("limit")
        );
    });
}

#[test]
fn a_store_has_one_place() {
    for json in [r#"{"path":"/x","extra":1}"#, r#"["/x",1,1,1]"#, "null"] {
        let mut input = serde_json::Deserializer::from_str(json);
        assert!(config(&mut input).is_err(), "{json}");
    }
    let open = |shared: &str| {
        let text =
            format!(r#"{{"shared":{shared},"database":"postgresql://u:two@127.0.0.1:9/app"}}"#);
        crate::Services::open(serde_json::from_str(&text).unwrap()).err()
    };
    for shared in [
        "{}",
        r#"{"path":"/x","url":"postgresql://v:p@127.0.0.1:9/app"}"#,
        r#"{"path":"/x","name":"shop"}"#,
        r#"{"path":"/x","ca":"/ca.pem"}"#,
        r#"{"path":"postgresql://v:p@127.0.0.1:9/app"}"#,
        r#"{"url":"/x"}"#,
        r#"{"url":"mysql://v:p@127.0.0.1:9/app"}"#,
        r#"{"url":"postgresql://v:p@db.example.org/app"}"#,
        r#"{"url":"postgresql://v:p@127.0.0.1:9/app","name":"a_b"}"#,
        r#"{"url":"postgresql://v:p@127.0.0.1:9/app","maxKeys":0}"#,
        // Application SQL of the same user could change what is kept here.
        r#"{"url":"postgresql://u:one@127.0.0.1:9/app"}"#,
    ] {
        assert_eq!(open(shared), Some("configuration"), "{shared}");
    }
    let own = r#"{"url":"postgresql://v:one@127.0.0.1:9/app"}"#;
    assert_eq!(open(own), Some("unavailable"));
}

#[test]
fn a_large_write_evicts_in_bounded_steps() {
    each(|lab| {
        let rows = MAX_EVICTIONS * 5 + 10;
        let mut s = lab.shared(serde_json::json!({"maxBytes": rows}));
        match &lab.kind {
            Kind::File(_) | Kind::Redis(_) => lab.sql(&format!(
                "WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i+1 FROM n WHERE i<{rows})
                 INSERT INTO entries(key,value,bytes,expires_at)
                 SELECT 'row' || i, 'v', 1, 9000000000000 FROM n"
            )),
            Kind::Server(_) => lab.sql(&format!(
                "INSERT INTO entries SELECT 'row' || i, 'v', 1, now()+interval '1 day'
                 FROM generate_series(1,{rows}) i;
                 UPDATE totals SET items={rows}, bytes={rows} WHERE kind='entries'"
            )),
        }
        let large = "v".repeat(rows as usize);
        let put = ["shared.put", "large", &large, "1000"];
        // Each refused write keeps what it freed, so retrying makes progress.
        let mut left = rows;
        while let Err(code) = run(&mut s, &put) {
            assert_eq!(code, "limit");
            let now = lab.counted()[0];
            assert!(now < left);
            left = now;
        }
        assert!(left < rows);
        assert_eq!(lab.counted()[..2], [1, rows]);
    });
}
