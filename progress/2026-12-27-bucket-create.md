# `create()` says when the bucket was there already

`bucket.open().create()` returned true for a bucket that existed on a server that answers 200 to making your own bucket again, such as AWS in `us-east-1` and RustFS. The provider now looks for the bucket first. `kscript-services` goes to 0.1.0-rc.43.

## Tried against RustFS

With the plan of `kscript/rustfs` and the image `docker.io/rustfs/rustfs@sha256:2b7ab5b97481d4670de29826b09999ec809ad94e1825cec39642023477742620`: the container becomes healthy, and create, put, read, list, copy, a signed link and a folder delete work, also for a name with spaces and letters outside ASCII. This was by hand; no test of the build fetches the image.

`rustfs.settings()` gives the settings of a `kscript/run` setup. The provider's own file names the server under `buckets`, as `kscript/bucket` describes.
