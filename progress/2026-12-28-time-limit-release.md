# Which release has the job time limit

`kscript/job` 0.2.0-rc.17: its README and source named the release after 0.18.0. v0.19.0 was tagged before the time limit was merged into kscript-lang, so `timeout:` and `fn failed` do nothing on 0.19.0 and older. No code changes.
