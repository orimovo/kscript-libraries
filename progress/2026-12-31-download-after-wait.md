# A download right after a wait is tried twice

Queue run 53005632141 failed in two jobs that asked for `native-linux-x64` a
second after it was made. The wait step saw it in the list of the run, then
`actions/download-artifact` said "Artifact not found". The artifact was there.

The downloads that follow a wait now use `.github/actions/download-artifact`,
which tries once more 10 seconds after a failure. A run without the lag waits no
longer, a second failure fails the job, and a wrong digest stays an error.
Publishing and signing steps are unchanged.

An action takes no YAML anchor, unlike a workflow, so the two `with` blocks are
written out and a test keeps them equal and refuses anchors in every action.

Not checked: the second try itself, which needs GitHub to lag. The test reads
the workflows and the action.
