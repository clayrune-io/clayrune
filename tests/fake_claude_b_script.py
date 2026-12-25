"""Stand-in `claude` Mode B CLI that plays a script, for
tests/test_reader_state_b_restart.py (MC-1150). Not a test module.

    fake_claude_b_script.py <script.json> <go_file>

The script is a JSON list of steps, played in order:

    {"line": {...}}      print one stream-json line
    {"raw": "text"}      print a non-JSON line
    {"sleep": 0.3}       wait
    {"wait_go": true}    wait until <go_file> exists (the test's cut point)
    {"exit": 0}          exit now with this code

After the last step it reads stdin to EOF and exits 0, as the real Mode B CLI
stays alive between turns. Lines are written with "\n" on every platform.
"""
import json
import os
import sys
import time


def main(argv):
    sys.stdout.reconfigure(newline='\n', encoding='utf-8')
    with open(argv[0], 'r', encoding='utf-8') as f:
        steps = json.load(f)
    go = argv[1]
    end = time.time() + 180                      # never outlive a failed cleanup
    for step in steps:
        if 'line' in step:
            print(json.dumps(step['line']), flush=True)
        elif 'raw' in step:
            print(step['raw'], flush=True)
        elif 'sleep' in step:
            time.sleep(float(step['sleep']))
        elif step.get('wait_go'):
            while not os.path.exists(go) and time.time() < end:
                time.sleep(0.02)
        elif 'exit' in step:
            return int(step['exit'])
    while time.time() < end:
        if not sys.stdin.readline():
            break
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
