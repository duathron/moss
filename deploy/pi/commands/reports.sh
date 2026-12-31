# shellcheck shell=bash
# sudo mossd reports [--share]: the feedback of the parents and what they have reported from their protocol, without
# saying who (docs/pi.md). With --share nothing confidential of the feedback: for whoever repairs moss.
nur_offen
[[ $# == 0 || ($# == 1 && $1 == --share) ]] || halt "So geht es: sudo mossd reports, oder zum Weitergeben: sudo mossd reports --share"
moss chat moss.admin --db "$DB" reported "$@"
