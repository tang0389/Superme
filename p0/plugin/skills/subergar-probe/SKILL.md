---
name: subergar-probe
description: Check a running local Subergar P0 gateway when the user requests its connectivity, instance identity, or echo probe. Does not install the plugin or configure a client.
---

Use the tools exposed by the plugin's `subergar-p0` MCP connection.

Call `p0_identity` to identify the connected gateway instance. For an echo check,
call `p0_echo` with the user's requested message and a distinct `caller_tag` for
this check. Verify that both fields in the result match the submitted values.
The caller tag correlates test requests; it is not authenticated identity.

Call `p0_increment` only if the user requests a counter check. It changes the
shared instance counter, and accepts a positive integer amount.

If echo is absent or a cached echo call is rejected, report that it may have been
disabled in the gateway. Do not enable it through another interface on your own.
If the connection fails, report the failure and that this package expects a
separately running gateway at `http://127.0.0.1:8765/mcp`.

Report the tools actually called and the returned values. A successful MCP probe
does not establish skill activation, application compatibility, conversation
capture, or provider connectivity. This P0 package contains no model provider.
