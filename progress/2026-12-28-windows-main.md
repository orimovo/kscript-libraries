# Share Windows package work on pushes to main

In 52277818708 the Windows worker ran for 470 seconds. Branch benchmark
52279049074 ran all 52 package commands once across four workers, with a
longest Windows package job of 178 seconds. These runs had different runner
load and cache conditions. Apply the same split to main pushes. Manual
release and compiler-override runs retain the original single job.
Each worker still verifies its command receipts. A host cache miss can
require four local builds. The workflow gate waits for every shard.

Run python3 -B tests/cut_release.py and actionlint. Check the Windows
package worker receipts and elapsed time on a main push.
