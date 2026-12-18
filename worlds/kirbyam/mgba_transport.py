"""Connector startup and ROM probe recovery without changing shared AP."""
import json
from typing import cast

from worlds._bizhawk import BizHawkContext, RequestFailedError, disconnect


# Stock get_hash sends this standalone request via json.dumps.
_HASH_REQUEST = json.dumps([{"type": "HASH"}])


class KirbyMGBATransport(BizHawkContext):
    """BizHawkContext transport subclass hardening mGBA VERSION/HASH/self-connect checks."""

    async def _send_message(self, message: str) -> str:
        if message != "VERSION":
            response = cast(str, await super()._send_message(message))
            if message == _HASH_REQUEST:
                try:
                    replies = json.loads(response)
                except json.JSONDecodeError:
                    return response  # Keep stock handling for malformed data.
                if (isinstance(replies, list) and len(replies) == 1
                        and isinstance(reply := replies[0], dict)
                        and reply.get("type") == "ERROR" and isinstance(reply.get("err"), str)):
                    # Keep the unknown cartridge out of the stock watcher.
                    # The stock watcher retries this exception on its next tick.
                    raise RequestFailedError("KirbyAM connector could not read the cartridge checksum")
            return response

        # Linux can connect a socket to itself when an ephemeral source port
        # equals the absent connector's destination port. Reject it before I/O.
        if self.streams is not None:
            writer = self.streams[1]
            local = writer.get_extra_info("sockname")
            peer = writer.get_extra_info("peername")
            if local is not None and local == peer:
                disconnect(self)
                raise RequestFailedError("KirbyAM rejected a self-connected connector socket")

        try:
            response = cast(str, await super()._send_message(message))
            int(response)
        except ValueError as exc:  # includes UnicodeDecodeError
            # The shared watcher already retries RequestFailedError. Closing
            # here also discards any pending bytes from the invalid handshake.
            disconnect(self)
            raise RequestFailedError("KirbyAM received an invalid connector VERSION reply") from exc
        return response
