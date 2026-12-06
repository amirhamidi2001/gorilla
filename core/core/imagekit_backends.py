"""imagekit cache-file backend that survives missing source files."""

import logging

from imagekit.cachefiles.backends import CacheFileState, Simple

logger = logging.getLogger(__name__)


class SafeSimple(Simple):
    """Like ``Simple``, but a missing source image doesn't crash the page.

    With the stock backend, rendering ``product.thumb.url`` for a row whose
    original file is gone from storage raises FileNotFoundError and the whole
    page returns HTTP 500. Here it is logged and the template gets the (broken)
    URL, i.e. one missing picture instead of an error page.
    """

    def generate_now(self, file, force=False):
        try:
            super().generate_now(file, force=force)
        except FileNotFoundError:
            self.set_state(file, CacheFileState.DOES_NOT_EXIST)
            logger.warning("imagekit: source image missing for %s", file.name)
