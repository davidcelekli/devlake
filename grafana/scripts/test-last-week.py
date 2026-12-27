#!/usr/bin/env python3
# Licensed to the Apache Software Foundation (ASF) under one or more
# contributor license agreements.  See the NOTICE file distributed with
# this work for additional information regarding copyright ownership.
# The ASF licenses this file to You under the Apache License, Version 2.0
# (the "License"); you may not use this file except in compliance with
# the License.  You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Test the "Last Week" panels and the two tables sorted by queue time of the Weekly Bug Retro dashboard.

usage: test-last-week.py DASHBOARD_DIR DATABASE_CLIENT...
  test-last-week.py grafana/dashboards/mysql mysql -h127.0.0.1 -uroot -padmin
  test-last-week.py grafana/dashboards/postgresql psql "$DB_URL"

It needs Python 3 and the mysql or psql client. The invented data goes into a new database (MySQL) or schema
(PostgreSQL), which is dropped at the end. Use a throwaway server all the same.
"""
import datetime as dt, json, os, re, subprocess, sys, uuid

if len(sys.argv) < 3:
    sys.exit(__doc__)
DIR, *CLIENT = sys.argv[1:]
PG = os.path.basename(os.path.abspath(DIR)) == 'postgresql'
SCHEMA = 'dashboard_test_' + uuid.uuid4().hex
UTC_OFFSET = 0  # hours between UTC and the time zone of the database session

# Bug: time, days. For each one there is an open bug created at that time and a fixed one resolved at that time with
# that lead time, which has a small letter. The rows are not in the order of time, so that a missing sort shows.
BUGS = {'C': ('2026-12-14 09:00:00', 3), 'H': ('2026-12-21 09:00:00', 90), 'E': ('2026-12-18 12:00:00', 4),
        'A': ('2026-12-13 23:59:59', 90), 'F': ('2026-12-20 23:59:59', 5), 'G': ('2026-12-21 00:00:00', 90),
        'B': ('2026-12-14 00:00:00', 1), 'I': ('2026-12-21 10:00:00', 90), 'D': ('2026-12-16 12:00:00', 2),
        'Z': ('2026-11-25 12:00:00', 7)}
# The end of the selected time range. In all but the last one, last week is December 14 to 20, so B to F.
ENDS = ['2026-12-21 00:00:00.000', '2026-12-24 08:00:00.000', '2026-12-24 15:00:00.000', '2026-12-27 23:59:59.999']
EARLIER = '2026-12-02 15:00:00.000'  # last week is November 23 to 29, so only Z

# Panel: expected first column (or both, for the pie) for B to F, and for Z
WEEK = {6: ('5', '1'), 26: ('High 2, Low 3', 'High 1'), 4: ('B, C, D, E, F', 'Z'), 8: ('5', '1'), 24: ('3', '7'),
        10: ('b, c, d, e, f', 'z'), 23: ('f, e, c, d, b', 'z')}
QUEUE = 'Z, A, B, C, D, E, F, G, H, I'  # longest wait first


def run(sql, inside=True):
    """Run SQL in one client session and return the rows, or the error."""
    if PG:
        start = f"\\set QUIET on\n\\set ON_ERROR_STOP on\n\\pset format unaligned\n\\pset fieldsep '\\t'\n" \
                f"\\pset tuples_only on\nset time zone interval '{UTC_OFFSET:+03d}:00' hour to minute;\n"
        start += f'set search_path to {SCHEMA};\n' if inside else ''
    else:
        start = f"set time_zone = '{UTC_OFFSET:+03d}:00';\n" + (f'use {SCHEMA};\n' if inside else '')
    done = subprocess.run(CLIENT + ([] if PG else ['-N']), input=start + sql, capture_output=True, text=True)
    if done.returncode:
        return None, ' '.join(line for line in done.stderr.splitlines() if 'ERROR' in line) or done.stderr
    return [line.split('\t') for line in done.stdout.splitlines()], None


def setup(sql, inside=True):
    error = run(sql, inside)[1]
    if error:
        sys.exit(f'FAIL: {error}\n{sql}')


def result(panel, end):
    """The rows of a panel as text, with the Grafana variables in its SQL filled in."""
    sql, values = panel['targets'][0]['rawSql'], {'issue_type': 'BUG', 'board_id': 'board', 'priority': 'High,Low'}
    millis = dt.datetime.fromisoformat(end + '+00:00') - dt.timedelta(hours=UTC_OFFSET)
    sql = sql.replace('$__to', str(round(millis.timestamp() * 1000)))
    for name, value in values.items():
        sql = sql.replace('${%s:csv}' % name, value)
        sql = re.sub(r'\$\{%s(:singlequote)?\}' % name, "'" + value.replace(',', "','") + "'", sql)
    rows, error = run(sql + ';')
    if error:
        return error
    if panel['id'] in (6, 8, 24):  # one number
        return f'{float(rows[0][0]):g}' if rows[0][0] not in ('', 'NULL') else 'NULL'
    if panel['id'] in (4, 10, 26):  # these have no order
        rows.sort()
    return ', '.join(' '.join(row) if panel['id'] == 26 else row[0].strip('# ') for row in rows)


def main():
    time = 'timestamptz' if PG else 'datetime(3)'
    text = ' varchar(255), '.join(('id', 'issue_key', 'title', 'url', 'creator_name', 'assignee_name', 'priority',
                                  'severity', 'type', 'status'))
    sql = [f'create table issues({text} varchar(255), created_date {time}, resolution_date {time}, '
           'lead_time_minutes bigint);', 'create table boards(id varchar(255));', "insert into boards values('board');",
           'create table board_issues(board_id varchar(255), issue_id varchar(255));']
    for key, (when, days) in BUGS.items():
        priority = 'High' if key in 'BCZ' else 'Low'
        for name, status, created, resolved in ((key, 'TODO', f"'{when}'", 'null'),
                                                (key.lower(), 'DONE', "'2026-01-01'", f"'{when}'")):
            sql += [f"insert into issues values('{name} {status}', '{name}', '', '', '', '', '{priority}', '', 'BUG', "
                    f"'{status}', {created}, {resolved}, {days * 1440});",
                    f"insert into board_issues values('board', '{name} {status}');"]
    setup('\n'.join(sql))

    with open(os.path.join(DIR, 'weekly-bug-retro.json')) as file:
        panels = {panel['id']: panel for panel in json.load(file)['panels']}
    cases = [(number, end, want[end == EARLIER]) for number, want in WEEK.items() for end in ENDS + [EARLIER]]
    cases += [(number, ENDS[-1], QUEUE) for number in (14, 31)]
    failed = 0
    for number, end, want in cases:
        got = result(panels[number], end)
        failed += got != want
        print(f"{'ok  ' if got == want else 'FAIL'} {panels[number]['title']} (panel {number}) | {end} | "
              f'got {got} | want {want}')
    print(f'{len(cases) - failed} of {len(cases)} checks passed')
    return 1 if failed else 0


setup(f"create {'schema' if PG else 'database'} {SCHEMA};", inside=False)
try:
    code = main()
finally:
    setup(f"drop {'schema' if PG else 'database'} {SCHEMA} {'cascade' if PG else ''};", inside=False)
sys.exit(code)
