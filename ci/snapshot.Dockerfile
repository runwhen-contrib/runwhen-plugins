FROM alpine:3.22

# The chart invokes cp inside this image to fill the import Job's shared volume.
# Keep the tar readable under the Job's non-root security context. Create the directory
# first: COPY --chmod also applies to directories it creates, and 0444 makes one unreadable.
WORKDIR /snapshot
COPY --chmod=0444 snapshot.tar /snapshot/snapshot.tar
USER 65532:65532
