# Claude usage in a hosted pod

Set the pod's Claude Code status-line command to run
`python /path/to/pod_usage_runner.py --out /run/clayrune/claude-usage.json`.
Claude Code supplies the status-line JSON on stdin during normal interactive
use. The script writes the observed 5-hour and weekly figures and their reset
times to the output path. For Claude Code setup, see the
[status-line documentation](https://code.claude.com/docs/en/statusline).

Set Clayrune's `claude_usage_source` to `runner` and point
`claude_usage_runner_doc` at that JSON file or its HTTP(S) URL. Replace any
older polling invocation with the status-line command. The reader accepts
the new status-line document format and expires observations after 15
minutes or at the reported reset, whichever comes first. A headless or idle
pod may have no fresh status-line sample.
