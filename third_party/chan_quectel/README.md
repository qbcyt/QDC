# QDC chan_quectel changes

The patch applies to [IchthysMaranatha/asterisk-chan-quectel at the pinned commit](https://github.com/IchthysMaranatha/asterisk-chan-quectel/tree/3d45c7f072131296a7e3c1a4faf5bb18751dbd87). It covers QDC changes for USB audio, call-state reconciliation, and multipart SMS. The build uses the upstream source and retains upstream copyright notices. See the [upstream attribution](https://github.com/IchthysMaranatha/asterisk-chan-quectel/blob/3d45c7f072131296a7e3c1a4faf5bb18751dbd87/COPYRIGHT.txt) and the [GPLv2 license](LICENSE.txt) for this patch and its driver source.

The patch is a source snapshot of the modified C and header files. The review excluded the site-specific modem configuration, standalone diagnostics, compiled modules and build outputs. This snapshot has no claim of byte-for-byte equivalence with a running binary. Build with `deploy/build-quectel.sh --qdc-patch` and validate on an isolated modem and SIM before use.
