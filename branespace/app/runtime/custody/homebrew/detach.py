"""Retain selections around the existing all-owner settlement/removal path."""

from branespace.app.runtime.custody.updates import _PackageOwnerRetirement

from .checkpoint import Checkpoint


class Detach(_PackageOwnerRetirement):
    def __init__(self, anchor, snapshot, operation, digest):
        super().__init__(anchor, snapshot, operation, digest)
        self.checkpoint = Checkpoint(anchor, operation)
        self.captured = False

    def prepare(self):
        result = super().prepare()
        self.checkpoint.capture(self.snapshot, self.running, self.digest)
        self.captured = True
        return result

    def retire(self):
        self.checkpoint.advance("captured", "detaching")
        # The existing implementation owns settlement, native manager unload and
        # public CAS. A checkpoint cannot substitute for any of those proofs.
        super().retire()
        self.checkpoint.fence()
        self.checkpoint.advance("detaching", "detached")

    def close(self):
        super().close()
        if self.captured and self.checkpoint.state()["phase"] == "captured":
            self.checkpoint.advance("captured", "cancelled")
