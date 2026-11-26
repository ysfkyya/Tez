#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
18-month synthetic telemetry for a large private OpenStack cloud.

Environment modelled
  * Region with 3 controllers (+ API-only nodes added by scale-outs), 3 network nodes,
    48 -> ~100 compute nodes in three hardware generations, Ceph (RBD) block storage.
  * ~64 -> ~100 projects, ~400 -> ~680 users, production / staging / dev / CI / data / ML tenants.
  * Local time Europe/Istanbul (UTC+3, no DST). Turkish public holidays, month-end batch,
    "Efsane Cuma" (Black Friday) traffic, summer slowdown.

Everything is derived from one latent state, in two passes:
  pass 1  tenant demand -> VM lifecycle -> quotas -> scheduler/capacity -> expansion decisions,
          Ceph growth, API load, network load
  events  incidents sampled from hazards that depend on pass-1 state (load, DB pressure, Ceph fill...)
  pass 2  metrics (hourly) + individual log lines; log_features.csv is an exact aggregation of
          the emitted WARNING/ERROR/CRITICAL lines plus a modelled INFO volume.

stdlib only. Deterministic for a given SEED.
usage: python3 generate.py <output_dir>
"""
import csv
import gzip
import math
import os
import random
import sys
import time
import zlib
from bisect import bisect_right
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from templates import TEMPLATES, PROG_GROUP  # noqa: E402

SEED = 20250101
START = datetime(2025, 1, 1)
END = datetime(2026, 7, 1)
NH = int((END - START).total_seconds() // 3600)
DAYM = 1440.0
OUT = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else 'out')


# ============================================================== utilities ===
def TT(h):
    return START + timedelta(hours=h)


def MIN(dt):
    return (dt - START).total_seconds() / 60.0


def clamp(x, a, b):
    return a if x < a else b if x > b else x


def sigmoid(x):
    if x < -50:
        return 0.0
    if x > 50:
        return 1.0
    return 1.0 / (1.0 + math.exp(-x))


def poisson(lam, r):
    if lam <= 0:
        return 0
    if lam < 30:
        L = math.exp(-lam)
        k, p = 0, r.random()
        while p > L:
            k += 1
            p *= r.random()
        return k
    return max(0, int(round(r.gauss(lam, math.sqrt(lam)))))


def binom(n, p, r):
    if n <= 0 or p <= 0:
        return 0
    if p >= 1:
        return n
    if n < 30:
        return sum(1 for _ in range(n) if r.random() < p)
    mu, sd = n * p, math.sqrt(n * p * (1 - p))
    return int(clamp(round(r.gauss(mu, sd)), 0, n))


def hex32(r):
    return '%032x' % r.getrandbits(128)


def uuid4(r):
    h = '%032x' % r.getrandbits(128)
    return '%s-%s-4%s-%s%s-%s' % (h[:8], h[8:12], h[13:16], '89ab'[int(h[16], 16) & 3], h[17:20], h[20:32])


def overlap(a0, a1, b0, b1):
    return max(0.0, min(a1, b1) - max(a0, b0))


class AR1:
    """mean-reverting multiplicative noise"""

    def __init__(self, r, sd, phi=0.85):
        self.r, self.sd, self.phi, self.x = r, sd, phi, 0.0

    def __call__(self):
        self.x = self.phi * self.x + self.r.gauss(0, self.sd * math.sqrt(1 - self.phi ** 2))
        return 1.0 + self.x


# =============================================================== calendar ===
WD = [0.04, 0.03, 0.025, 0.02, 0.02, 0.03, 0.07, 0.20, 0.52, 0.86, 0.97, 1.00,
      0.80, 0.82, 0.96, 0.98, 0.92, 0.74, 0.46, 0.27, 0.19, 0.15, 0.11, 0.07]
SAT = [0.05, 0.04, 0.03, 0.03, 0.03, 0.03, 0.04, 0.06, 0.09, 0.13, 0.16, 0.18,
       0.18, 0.17, 0.17, 0.16, 0.15, 0.13, 0.11, 0.10, 0.09, 0.08, 0.07, 0.06]
SUN = [round(x * 0.72, 4) for x in SAT]
CONS = [0.42, 0.30, 0.21, 0.16, 0.14, 0.15, 0.22, 0.36, 0.50, 0.60, 0.66, 0.70,
        0.76, 0.74, 0.72, 0.72, 0.74, 0.79, 0.86, 0.94, 1.00, 0.99, 0.88, 0.64]
BATCH = [0.55, 0.95, 1.0, 1.0, 0.95, 0.7, 0.3, 0.1, 0.06, 0.05, 0.05, 0.05,
         0.05, 0.05, 0.05, 0.05, 0.05, 0.05, 0.05, 0.06, 0.08, 0.10, 0.18, 0.35]

D = date
HOL = {D(2025, 1, 1): 1, D(2025, 3, 29): .5, D(2025, 3, 30): 1, D(2025, 3, 31): 1, D(2025, 4, 1): 1,
       D(2025, 4, 23): 1, D(2025, 5, 1): 1, D(2025, 5, 19): 1, D(2025, 6, 5): .5, D(2025, 6, 6): 1,
       D(2025, 6, 7): 1, D(2025, 6, 8): 1, D(2025, 6, 9): 1, D(2025, 7, 15): 1, D(2025, 8, 30): 1,
       D(2025, 10, 28): .5, D(2025, 10, 29): 1, D(2026, 1, 1): 1, D(2026, 3, 19): .5, D(2026, 3, 20): 1,
       D(2026, 3, 21): 1, D(2026, 3, 22): 1, D(2026, 4, 23): 1, D(2026, 5, 1): 1, D(2026, 5, 19): 1,
       D(2026, 5, 26): .5, D(2026, 5, 27): 1, D(2026, 5, 28): 1, D(2026, 5, 29): 1, D(2026, 5, 30): 1}
# consumer-traffic multipliers (e-commerce campaigns, holidays)
SPECIAL = {D(2025, 11, 11): 1.55, D(2025, 11, 24): 1.12, D(2025, 11, 25): 1.15, D(2025, 11, 26): 1.2,
           D(2025, 11, 27): 1.35, D(2025, 11, 28): 2.2, D(2025, 11, 29): 1.6, D(2025, 11, 30): 1.3,
           D(2025, 12, 1): 1.45, D(2025, 2, 13): 1.06, D(2025, 2, 14): 1.08, D(2026, 2, 13): 1.06,
           D(2026, 2, 14): 1.08, D(2025, 5, 10): 1.08, D(2026, 5, 9): 1.08}
for _d in range(5):
    SPECIAL[D(2025, 3, 24) + timedelta(days=_d)] = 1.12
    SPECIAL[D(2026, 3, 14) + timedelta(days=_d)] = 1.12
    SPECIAL[D(2025, 6, 1) + timedelta(days=_d)] = 1.07
    SPECIAL[D(2026, 5, 21) + timedelta(days=_d)] = 1.07
for _d in range(6):
    SPECIAL[D(2025, 12, 26) + timedelta(days=_d)] = 1.1


def is_bizday(d):
    return d.weekday() < 5 and HOL.get(d) != 1


def build_calendar():
    days = [(START + timedelta(days=i)).date() for i in range((END - START).days + 1)]
    month_end = set()
    by_month = defaultdict(list)
    for d in days:
        if is_bizday(d):
            by_month[(d.year, d.month)].append(d)
    for k, lst in by_month.items():
        month_end.update(lst[-2:])
        month_end.add(lst[0])
    qend = {3, 6, 9, 12}
    human, cons, batch, bizhour = [], [], [], []
    for h in range(NH):
        dt = TT(h)
        d, hh, wd = dt.date(), dt.hour, dt.weekday()
        hol = HOL.get(d)
        if hol == 1 or wd == 6:
            v = SUN[hh]
        elif wd == 5:
            v = SAT[hh]
        elif hol == .5 and hh >= 13:
            v = SUN[hh] * 1.3
        else:
            v = WD[hh]
        if (d.month == 7 and d.day >= 7) or d.month == 8:
            v *= 0.86
        if (d.month == 12 and d.day >= 29) or (d.month == 1 and d.day == 2):
            v *= 0.82
        human.append(v)
        c = CONS[hh] * (1.07 if (wd >= 5 or hol) else 1.0) * SPECIAL.get(d, 1.0)
        if d.day in (1, 15):
            c *= 1.04
        cons.append(c)
        b = BATCH[hh]
        if d in month_end:
            b = b * 1.7 + (0.35 if 13 <= hh <= 18 else 0.0)
            if d.month in qend or (d.month in (1, 4, 7, 10) and d.day <= 3):
                b *= 1.25
        batch.append(b)
        bizhour.append(1 if (is_bizday(d) and 8 <= hh < 19) else 0)
    return dict(human=human, cons=cons, batch=batch, bizhour=bizhour, month_end=month_end)


# ================================================================== world ===
KINDS = {
    #            vms  sd   vcpu ram  g/month  auto/h  vol_tb/vm  net  users  util-class
    'consumer': (24, .55, 4, 8, 0.026, 2200, 0.10, 95, (5, 11)),
    'web':      (14, .55, 4, 8, 0.020, 1200, 0.12, 22, (5, 10)),
    'batch':    (9, .45, 8, 16, 0.010, 300, 0.40, 6, (3, 7)),
    'data':     (20, .55, 8, 32, 0.020, 800, 0.90, 25, (6, 12)),
    'ml':       (7, .45, 16, 64, 0.030, 400, 0.60, 5, (4, 8)),
    'stg':      (9, .55, 4, 8, 0.015, 450, 0.08, 3, (8, 16)),
    'dev':      (10, .65, 2, 4, 0.015, 250, 0.05, 2, (10, 22)),
    'ci':       (4, .35, 4, 8, 0.020, 900, 0.05, 4, (12, 30)),
    'platform': (28, .45, 8, 16, 0.018, 5000, 0.25, 15, (5, 9)),
    'sandbox':  (3, .5, 2, 4, 0.010, 60, 0.03, 0.5, (1, 3)),
}

CATALOG = [
    ('payments', 'gateway', 'web', ['stg', 'dev']), ('payments', 'ledger', 'web', ['stg']),
    ('payments', 'fraud-api', 'web', ['stg']), ('ecom', 'storefront', 'consumer', ['stg', 'dev']),
    ('ecom', 'checkout', 'consumer', ['stg']), ('ecom', 'catalog', 'consumer', ['stg']),
    ('ecom', 'cart', 'consumer', []), ('mobile', 'backend', 'consumer', ['stg', 'dev']),
    ('mobile', 'push', 'consumer', []), ('crm', 'core', 'web', ['stg', 'dev']),
    ('crm', 'campaign', 'web', ['dev']), ('erp', 'integration', 'web', ['stg']),
    ('finance', 'reporting', 'batch', ['dev']), ('finance', 'closing', 'batch', []),
    ('hr', 'portal', 'web', ['dev']), ('hr', 'payroll', 'batch', []),
    ('data', 'lake', 'data', ['dev']), ('data', 'etl', 'data', ['stg']),
    ('data', 'warehouse', 'data', []), ('data', 'stream', 'data', ['stg']),
    ('ml', 'recsys', 'ml', ['dev']), ('ml', 'fraud-train', 'ml', []), ('ml', 'nlp', 'ml', ['dev']),
    ('search', 'elastic', 'consumer', ['stg']), ('search', 'indexer', 'batch', []),
    ('logistics', 'tracking', 'web', ['stg', 'dev']), ('logistics', 'routing', 'web', ['dev']),
    ('iam', 'sso', 'web', ['stg']), ('platform', 'k8s', 'platform', ['stg']),
    ('platform', 'monitoring', 'platform', []), ('platform', 'logging', 'platform', []),
    ('platform', 'registry', 'web', []), ('devops', 'ci', 'ci', []), ('devops', 'runners', 'ci', []),
    ('qa', 'automation', 'ci', []), ('qa', 'perf', 'stg', []), ('cms', 'web', 'consumer', ['stg']),
    ('cms', 'media', 'consumer', []), ('billing', 'invoice', 'batch', ['stg']),
    ('billing', 'rating', 'batch', []), ('support', 'desk', 'web', ['dev']),
    ('support', 'chatbot', 'web', ['dev']), ('sec', 'siem', 'data', []), ('sec', 'vault', 'web', []),
    ('bi', 'dashboards', 'web', ['dev']), ('bi', 'olap', 'data', []),
]
NEW_TEAMS = [
    ('partner', 'api', 'web', ['dev', 'stg']), ('loyalty', 'points', 'consumer', ['dev', 'stg']),
    ('iot', 'ingest', 'data', ['dev']), ('ai', 'llm-gateway', 'ml', ['dev', 'stg']),
    ('marketplace', 'seller', 'consumer', ['dev', 'stg']), ('ai', 'rag-search', 'ml', ['dev']),
    ('video', 'transcode', 'batch', ['dev']),
]
OVERRIDE_VMS = {'data-lake-prod': 64, 'platform-k8s-prod': 56, 'ecom-storefront-prod': 52,
                'mobile-backend-prod': 40, 'platform-logging-prod': 34, 'search-elastic-prod': 30,
                'devops-runners': 6, 'devops-ci': 5, 'ai-llm-gateway-prod': 26, 'marketplace-seller-prod': 30}
EPH = {'devops-runners': 150, 'devops-ci': 85, 'qa-automation': 45}
FLAVORS = {(2, 4): 'gp1.small', (2, 6): 'gp1.small.m', (4, 8): 'gp1.medium', (4, 10): 'gp1.medium.m',
           (4, 12): 'gp1.large', (8, 32): 'mem1.xlarge', (8, 48): 'mem1.2xlarge', (16, 64): 'cpu1.4xlarge',
           (8, 16): 'gp1.xlarge'}


class Project:
    pass


class User:
    __slots__ = ('uid', 'team', 'hired', 'left')


class Host:
    __slots__ = ('name', 'gen', 'threads', 'ram', 'add', 'rem', 'down', 'ip', 'rp', 'w_mem', 'w_cpu')


GENS = {'a': (64, 512), 'b': (96, 768), 'c': (128, 1024)}


def build_world(cal):
    r = random.Random(SEED)
    W = type('W', (), {})()
    W.r = r
    projects = []
    pre_start = []
    later = []
    for team, app, pk, extras in CATALOG:
        envs = ['prod'] + extras
        for env in envs:
            kind = pk if env == 'prod' else env
            if pk == 'ci':
                name = '%s-%s' % (team, app)
                kind = 'ci'
            else:
                name = '%s-%s-%s' % (team, app, env)
            (pre_start if (env == 'prod' or r.random() < 0.52) else later).append((team, app, kind, env, name))
    # new teams: dev first, then stg, then prod
    t0 = MIN(datetime(2025, 2, 10))
    span = MIN(datetime(2026, 4, 20)) - t0
    newteam_joins = []
    for i, (team, app, pk, extras) in enumerate(NEW_TEAMS):
        base = t0 + span * (i + r.uniform(0.1, 0.9)) / len(NEW_TEAMS)
        seq = [e for e in ['dev', 'stg'] if e in extras] + ['prod']
        tt = base
        for env in seq:
            kind = pk if env == 'prod' else env
            newteam_joins.append(((team, app, kind, env, '%s-%s-%s' % (team, app, env)), tt))
            tt += r.uniform(18, 55) * DAYM
    # later envs of existing teams spread through the period
    lj = []
    for item in later:
        lj.append((item, MIN(datetime(2025, 1, 13)) + r.random() * (MIN(datetime(2026, 6, 1)) - MIN(datetime(2025, 1, 13)))))
    # personal sandboxes (8, slowly)
    sb = [(('sandbox', 'u%02d' % i, 'sandbox', 'sandbox', 'sandbox-u%02d' % i),
           (-r.uniform(10, 400) * DAYM if i < 4 else MIN(datetime(2025, 3, 1)) + r.random() * MIN(datetime(2026, 5, 1))))
          for i in range(9)]
    allp = [(it, -r.uniform(30, 1500) * DAYM) for it in pre_start] + lj + newteam_joins + sb

    def bizjoin(m):
        if m < 0:
            return m
        dt = START + timedelta(minutes=m)
        while not is_bizday(dt.date()):
            dt += timedelta(days=1)
        dt = dt.replace(hour=r.randint(9, 16), minute=r.randint(0, 59))
        return MIN(dt)

    for (team, app, kind, env, name), join in allp:
        k = KINDS[kind]
        p = Project()
        p.name, p.team, p.app, p.kind, p.env = name, team, app, kind, env
        p.pid = hex32(r)
        p.join = bizjoin(join)
        p.ramp = r.uniform(20, 60) * DAYM
        p.decom = None
        base = OVERRIDE_VMS.get(name, k[0] * math.exp(r.gauss(0, k[1]) - k[1] ** 2 / 2))
        p.base = max(1.0, base)
        p.g = max(-0.005, r.gauss(k[4], k[4] * 0.45))
        p.vcpu, p.ram = k[2], int(k[3] * r.choice([0.5, 1, 1, 1, 2]) if k[3] >= 8 else k[3])
        if (p.vcpu, p.ram) not in FLAVORS:
            FLAVORS[(p.vcpu, p.ram)] = 'gp1.c%dm%d' % (p.vcpu, p.ram)
        p.flavor = FLAVORS[(p.vcpu, p.ram)]
        p.big = p.ram >= 32
        p.auto = k[5] * math.exp(r.gauss(0, 0.4))
        p.vol = k[6] * math.exp(r.gauss(0, 0.35))
        p.data0 = (r.uniform(20, 45) if name == 'data-lake-prod' else (r.uniform(2, 12) if kind == 'data' else 0.0))
        p.data_rate = (0.09 if name == 'data-lake-prod' else (0.012 if kind == 'data' else 0.0)) * r.uniform(0.7, 1.3)
        p.net = k[7] * math.exp(r.gauss(0, 0.5))
        p.users_range = k[8]
        p.eph = EPH.get(name, 0.0)
        p.steps = []
        if r.random() < 0.22:
            p.steps.append((r.uniform(MIN(datetime(2025, 2, 1)), MIN(datetime(2026, 6, 1))), r.uniform(1.15, 1.45)))
        p.cur = 0
        p.net_id, p.router_id, p.subnet = uuid4(r), uuid4(r), uuid4(r)
        p.cip = '10.%d.%d.%d' % (r.choice([200, 201, 202]), r.randint(0, 255), r.randint(2, 250))
        p.ticket_at = None
        p.vol_tb = 0.0
        projects.append(p)
    # decommissions (3 non-prod / legacy projects)
    cands = [p for p in projects if p.join < 0 and p.env in ('dev', 'stg') and p.kind != 'ci']
    for p in r.sample(cands, 3):
        p.decom = r.uniform(MIN(datetime(2025, 5, 1)), MIN(datetime(2026, 5, 1)))
    legacy = [p for p in projects if p.name == 'erp-integration-stg']
    if legacy:
        legacy[0].decom = MIN(datetime(2025, 9, 15, 10))

    # ---- calibrate VM scale so initial memory allocation ratio ~0.71 on 48 gen-a hosts
    def tgt0(p):
        return p.base if p.join <= 0 else 0.0
    alloc0 = sum(tgt0(p) * p.ram for p in projects) + sum(p.eph * 0.3 * 8 for p in projects if p.join <= 0)
    usable0 = 48 * (512 - 16)
    W.vm_scale = 0.71 * usable0 / alloc0
    for p in projects:
        if p.name not in OVERRIDE_VMS:
            p.base *= W.vm_scale
        else:
            p.base *= max(0.8, W.vm_scale)
        p.eph *= 1.0
        # quotas: generous headroom, but growth eventually hits them
        p.q_inst = int(math.ceil(p.base * r.uniform(1.25, 1.6))) + 4
        p.q_gb = None
    # ---- users
    users = []
    teams = sorted(set(p.team for p in projects))
    team_first = {tm: min(p.join for p in projects if p.team == tm) for tm in teams}
    for tm in teams:
        tps = [p for p in projects if p.team == tm]
        n = int(sum(r.randint(*p.users_range) for p in tps) * 0.64) + 2
        if tm == 'sandbox':
            n = 9
        for i in range(n):
            u = User()
            u.uid, u.team = hex32(r), tm
            first = team_first[tm]
            if first < 0:
                u.hired = -r.uniform(1, 900) * DAYM if r.random() < 0.69 else r.uniform(0, MIN(END) - 20 * DAYM)
            else:
                u.hired = first + abs(r.gauss(0, 60 * DAYM)) if i > 2 else first - r.uniform(0, 5) * DAYM
            u.left = (r.uniform(max(u.hired, 0), MIN(END)) if r.random() < 0.075 else 1e12)
            users.append(u)
    by_team = defaultdict(list)
    for u in users:
        by_team[u.team].append(u)
    for p in projects:
        pool = by_team[p.team]
        k = min(len(pool), r.randint(*p.users_range))
        p.members = r.sample(pool, k)
        p.svc = [hex32(r) for _ in range(r.randint(1, 2))]
        p.svc_name = 'svc-%s-%s' % (p.team, p.app)
    # ---- hosts
    hosts = []
    for i in range(48):
        hosts.append(new_host(r, 'a', i + 1, -r.uniform(200, 900) * DAYM))
    W.projects, W.users, W.hosts, W.by_team = projects, users, hosts, by_team
    W.gen_count = {'a': 48, 'b': 0, 'c': 0}
    W.images = [uuid4(r) for _ in range(70)]
    W.fsid = uuid4(r)
    return W


def new_host(r, gen, idx, add):
    h = Host()
    h.gen = gen
    h.threads, h.ram = GENS[gen]
    h.name = 'cmp-%s-%03d' % (gen, idx)
    h.add, h.rem, h.down = add, 1e12, []
    h.ip = '10.40.%d.%d' % ({'a': 1, 'b': 2, 'c': 3}[gen], 10 + idx)
    h.rp = uuid4(r)
    h.w_mem = math.exp(r.gauss(0, 0.045))
    h.w_cpu = math.exp(r.gauss(0, 0.07))
    return h


def up_frac(hs, a, b):
    if hs.add >= b or hs.rem <= a:
        return 0.0
    f = min(b, hs.rem) - max(a, hs.add)
    for d0, d1 in hs.down:
        f -= overlap(max(a, hs.add), min(b, hs.rem), d0, d1)
    return max(0.0, f) / 60.0


# ================================================================= pass 1 ===
def target(p, m):
    if m < p.join:
        return 0.0
    months = (m - max(p.join, 0.0)) / (30.4 * DAYM) if p.join > 0 else m / (30.4 * DAYM)
    v = p.base * math.exp(p.g * months)
    if p.join > 0:
        v *= min(1.0, (m - p.join) / p.ramp) ** 0.75
    if p.decom is not None and m > p.decom:
        v *= max(0.0, 1 - (m - p.decom) / (14 * DAYM))
    for sm, mult in p.steps:
        if m > sm:
            v *= mult
    if p.kind == 'consumer':
        if MIN(datetime(2025, 11, 20)) <= m < MIN(datetime(2025, 12, 3)):
            v *= 1.32
        if MIN(datetime(2026, 3, 10)) <= m < MIN(datetime(2026, 3, 20)):
            v *= 1.12
    return v


def pfail(rm, rc, big):
    th = 0.915 if big else 0.945
    return min(0.97, sigmoid((rm - th) / 0.010) + sigmoid((rc - 0.95) / 0.01))


def maint_windows():
    out = []
    d = date(2025, 1, 1)
    while d < END.date():
        first = d.replace(day=1)
        sats = [first + timedelta(days=i) for i in range(31) if (first + timedelta(days=i)).month == first.month
                and (first + timedelta(days=i)).weekday() == 5]
        s = sats[1]
        if not (s.year == 2025 and s.month == 10):  # October 2025 window used for the release upgrade
            st = datetime(s.year, s.month, s.day, 23, 0)
            out.append((MIN(st), MIN(st + timedelta(hours=5, minutes=30))))
        d = (first + timedelta(days=32)).replace(day=1)
    return out


def pass1(W, cal):
    r = random.Random(SEED + 1)
    P, hosts = W.projects, W.hosts
    human, cons, batch = cal['human'], cal['cons'], cal['batch']
    MW = maint_windows()
    W.maint = MW
    A = defaultdict(lambda: [0.0] * NH)
    A['nvh'] = [None] * NH
    A['qden'] = [None] * NH
    A['nearq'] = [None] * NH
    changes = []           # change events (expansions, scale-outs, tuning ...)
    host_failures = []
    # host failure times (hardware) ~ 7 over the period
    hf_times = sorted(r.uniform(MIN(datetime(2025, 1, 20)), MIN(datetime(2026, 6, 25))) for _ in range(7))
    hf_i = 0
    for p in P:
        p.cur = int(round(target(p, 0.0))) if p.join <= 0 else 0
    pending_c = None       # (arrive_min, n, gen)
    pending_s = None       # (arrive_min, tb)
    pending_api = None
    ceph_total = 420.0
    ceph_events = []
    n_osd = 120
    api_nodes = 3
    api_events = []        # (min, nodes)
    rm_hist, u_hist = [], []
    decom_a_at = None
    last_arrival = -1e9
    vm_ram_prev, vm_vcpu_prev = None, None
    noise_req = AR1(r, 0.035, 0.9)
    noise_net_i = AR1(r, 0.05, 0.9)
    noise_net_o = AR1(r, 0.05, 0.9)
    snap_factor = 0.055
    retention_change = MIN(datetime(2025, 9, 22, 10, 30))
    changes.append(dict(etype='snapshot_retention_change', start=retention_change, end=retention_change + 30,
                        desc='Volume snapshot retention reduced from 14 to 10 days (cleanup job)', services='cinder'))
    ml_burst = {}
    for p in P:
        if p.kind == 'ml':
            ser = [0.0] * NH
            m = r.uniform(0, 20) * 24
            while m < NH:
                dur = int(r.uniform(18, 110))
                for x in range(int(m), min(NH, int(m) + dur)):
                    ser[x] = 1.0
                m += dur + r.uniform(4, 18) * 24
            ml_burst[p.pid] = ser
    W.ml_burst = ml_burst
    SNAP = []
    W.snap = SNAP
    alloc_ram = sum(p.cur * p.ram for p in P)
    alloc_vcpu = sum(p.cur * p.vcpu for p in P)
    eph_prev = 0.0
    for h in range(NH):
        a, b = 60.0 * h, 60.0 * h + 60.0
        dt = TT(h)
        # ------------------------------------------------ daily decisions
        if h % 24 == 0 and h > 0:
            rmax = max(rm_hist[-72:])
            if pending_c is None and rmax > 0.845 and a - last_arrival > 12 * DAYM:
                usable_now = sum((hs.ram - 16) for hs in hosts if hs.add < a and hs.rem > a)
                proj_alloc = rmax * sum((hs.ram - 16) for hs in hosts if hs.add < a and hs.rem > a) * 1.22
                gen = 'b' if dt < datetime(2025, 12, 1) else 'c'
                node_ram = GENS[gen][1] - 16
                n = int(math.ceil((proj_alloc / 0.74 - usable_now) / node_ram))
                n = max(8, int(math.ceil(n / 4.0)) * 4)
                lead = r.uniform(35, 55) + (r.uniform(20, 35) if r.random() < 0.4 else 0.0)
                arr = dt + timedelta(days=lead)
                while arr.weekday() != 1:
                    arr += timedelta(days=1)
                pending_c = (MIN(arr.replace(hour=10, minute=0)), n, gen, a)
                changes.append(dict(etype='capacity_order', start=a + 9.5 * 60, end=a + 9.5 * 60 + 1,
                                    desc='Purchase order for %d gen-%s compute nodes (7-day peak RAM allocation %.1f%%)'
                                    % (n, gen, rmax * 100), services='nova'))
            if pending_c is not None and a >= pending_c[0]:
                arr, n, gen, _ = pending_c
                for i in range(n):
                    W.gen_count[gen] += 1
                    day_off = (i * 2) // n
                    add = arr + day_off * DAYM + r.uniform(0, 6 * 60)
                    hosts.append(new_host(r, gen, W.gen_count[gen], add))
                changes.append(dict(etype='compute_expansion', start=arr, end=arr + DAYM + 6 * 60,
                                    desc='%d gen-%s compute nodes (%d threads / %d GB each) enabled in nova' %
                                    (n, gen, GENS[gen][0], GENS[gen][1]), services='nova, neutron'))
                if gen == 'c' and decom_a_at is None:
                    decom_a_at = arr + 21 * DAYM
                pending_c = None
                last_arrival = arr
            if decom_a_at is not None and decom_a_at > 0 and a >= decom_a_at:
                if max(rm_hist[-72:]) < 0.78:
                    olds = [hs for hs in hosts if hs.gen == 'a' and hs.rem > a][:8]
                    for i, hs in enumerate(olds):
                        hs.rem = a + 10 * 60 + (i // 3) * DAYM + r.uniform(0, 300)
                    changes.append(dict(etype='compute_decommission', start=a + 600, end=a + 3 * DAYM,
                                        desc='Hardware refresh: %d gen-a nodes drained (live-migration) and removed: %s'
                                        % (len(olds), ', '.join(x.name for x in olds)), services='nova'))
                    decom_a_at = -1
                else:
                    decom_a_at += 14 * DAYM
            ceph_util = A['disk_used'][h - 1] / ceph_total
            if pending_s is None and ceph_util > 0.75:
                lead = r.uniform(40, 65)
                arr = dt + timedelta(days=lead)
                while arr.weekday() != 2:
                    arr += timedelta(days=1)
                tb = 140.0 if ceph_total < 500 else 160.0
                pending_s = (MIN(arr.replace(hour=10)), tb)
                changes.append(dict(etype='storage_order', start=a + 600, end=a + 601,
                                    desc='Ceph expansion ordered: +%.0f TB usable (cluster at %.1f%%)' % (tb, ceph_util * 100),
                                    services='ceph'))
            if pending_s is not None and a >= pending_s[0]:
                ceph_total += pending_s[1]
                n_osd += int(pending_s[1] / 140.0 * 48)
                ceph_events.append((pending_s[0], ceph_total, n_osd))
                pending_s = None
            umax = max(u_hist[-72:])
            if pending_api is None and umax > 0.86 and (not api_events or a - api_events[-1][0] > 45 * DAYM):
                lead = r.uniform(18, 32)
                arr = dt + timedelta(days=lead)
                while arr.weekday() != 1:
                    arr += timedelta(days=1)
                pending_api = MIN(arr.replace(hour=21))
                changes.append(dict(etype='api_scaleout_order', start=a + 600, end=a + 601,
                                    desc='Control-plane scale-out planned: +2 API nodes (7-day peak API utilisation %.0f%%)'
                                    % (umax * 100), services='nova-api, neutron-server, keystone, cinder-api, placement'))
            if pending_api is not None and a >= pending_api:
                api_events.append((pending_api, api_nodes + 2))
                changes.append(dict(etype='api_scaleout', start=pending_api, end=pending_api + 150,
                                    desc='API nodes api-%02d, api-%02d added behind haproxy' % (api_nodes + 1, api_nodes + 2),
                                    services='nova-api, neutron-server, keystone, cinder-api, placement'))
                api_nodes += 2
                pending_api = None
        # ------------------------------------------------ host failures
        while hf_i < len(hf_times) and hf_times[hf_i] < b:
            tf = hf_times[hf_i]
            cand = [hs for hs in hosts if hs.add < tf - 7 * DAYM and hs.rem > tf + 10 * DAYM and not hs.down]
            hs = r.choice(cand)
            repair = r.uniform(26, 130) * 60
            hs.down.append((tf, tf + repair))
            host_failures.append(dict(host=hs, start=tf, end=tf + repair,
                                      cause=r.choice(['DIMM uncorrectable ECC error (machine check exception)',
                                                      'kernel panic in i40e driver', 'PSU failure and BMC lost power',
                                                      'RAID controller failure on boot volume',
                                                      'NIC bond lost both links (ToR port flap)'])))
            hf_i += 1
        # ------------------------------------------------ capacity
        thr = ram = nup = 0.0
        for hs in hosts:
            f = up_frac(hs, a, b)
            if f:
                thr += f * hs.threads
                ram += f * hs.ram
                nup += f
        mf = 1.0
        for w0, w1 in MW:
            if w0 < b and w1 > a:
                mf -= 0.08 * overlap(a, b, w0, w1) / 60.0
        usable = (ram - 16 * nup) * mf
        rm = (alloc_ram + eph_prev * 8) / usable
        rc = (alloc_vcpu + eph_prev * 4) / (thr * 4.0 * mf)
        pf_s, pf_b = pfail(rm, rc, False), pfail(rm, rc, True)
        # ------------------------------------------------ tenants
        hu = human[h]
        act = 0.12 + 0.88 * hu
        nvh = {}
        qden = {}
        creates = deletes = 0
        users_active = 0
        for p in P:
            T_ = target(p, b)
            if T_ <= 0 and p.cur == 0:
                continue
            # quota ticket resolution
            if p.ticket_at is not None and a >= p.ticket_at:
                p.q_inst = int(math.ceil(max(p.q_inst * 1.4, T_ * 1.3))) + 2
                p.ticket_at = None
            gap = T_ - p.cur
            att = 0
            if gap > 0.3:
                att = min(int(math.ceil(gap)) + 2, poisson(gap * 0.085 * act + 0.02, r))
            churn_rate = {'prod': 0.0012, 'stg': 0.003, 'dev': 0.004}.get(p.env, 0.002)
            rep = min(p.cur, poisson(p.cur * churn_rate * act, r))
            if rep:
                p.cur -= rep
                alloc_ram -= rep * p.ram
                alloc_vcpu -= rep * p.vcpu
                deletes += rep
            cr = att + rep
            if cr:
                allowed = min(cr, max(0, p.q_inst - p.cur))
                den = cr - allowed
                if den:
                    qden[p] = den
                    if p.ticket_at is None:
                        dd = dt + timedelta(days=r.uniform(1.5, 6))
                        while not is_bizday(dd.date()):
                            dd += timedelta(days=1)
                        p.ticket_at = MIN(dd.replace(hour=r.randint(10, 16), minute=r.randint(0, 59)))
                fails = binom(allowed, pf_b if p.big else pf_s, r)
                if fails:
                    nvh[p] = fails
                ok = allowed - fails
                p.cur += ok
                alloc_ram += ok * p.ram
                alloc_vcpu += ok * p.vcpu
                creates += ok
            if gap < -0.3 and p.cur > 0:
                dl = min(p.cur, poisson(-gap * 0.1 * act + 0.03, r))
                p.cur -= dl
                alloc_ram -= dl * p.ram
                alloc_vcpu -= dl * p.vcpu
                deletes += dl
        # ephemeral CI instances
        eph_t = eph_att = eph_fail = 0.0
        months = h / 730.0
        for p in P:
            if p.eph and target(p, b) > 0:
                e = p.eph * (0.08 + hu) * math.exp(0.022 * months)
                eph_t += e
        eph_att = eph_t / 1.1
        eph_fail = eph_att * pf_s
        eph_now = eph_t * (1 - pf_s)
        if eph_fail > 0.05:
            ci_ps = [p for p in P if p.eph and target(p, b) > 0]
            tot = sum(p.eph for p in ci_ps)
            for p in ci_ps:
                k = poisson(eph_fail * p.eph / tot, r)
                if k:
                    nvh[p] = nvh.get(p, 0) + k
        eph_prev = eph_now
        # near-quota projects
        nearq = [p for p in P if p.cur > 0 and p.cur / max(1, p.q_inst) >= 0.85]
        # users
        if h % 24 == 0 or h == 0:
            act_teams = set(p.team for p in P if target(p, b) > 0)
            users_active = sum(1 for u in W.users if u.hired <= a < u.left and u.team in act_teams)
            ua_cache = users_active
        users_active = ua_cache
        # ------------------------------------------------ storage (TB)
        vol_sum = sum(p.cur * p.vol for p in P)
        data_sum = sum(p.data0 + p.data_rate * max(0.0, (a - max(p.join, 0)) / DAYM) for p in P
                       if p.data0 and (target(p, b) > 0))
        days = a / DAYM
        img = 9.0 + 0.012 * days
        if a >= retention_change:
            snap_factor = 0.042
        wk = ((dt.weekday() + 1) % 7 + (dt.hour - 3) / 24.0) / 7.0
        snaps = snap_factor * vol_sum * (1 + 0.15 * wk)
        A['vol_sum'][h] = vol_sum
        disk_used = (vol_sum + data_sum) * W.disk_scale + img + snaps * W.disk_scale if hasattr(W, 'disk_scale') else 0
        if not hasattr(W, 'disk_scale'):
            W.disk_scale = (0.585 * 420.0 - img - 0) / (vol_sum + data_sum + snaps)
            disk_used = (vol_sum + data_sum + snaps) * W.disk_scale + img
        # ------------------------------------------------ API load
        auto = 0.0
        for p in P:
            T0 = target(p, b)
            if T0 > 0 or p.cur > 0:
                auto += p.auto * math.sqrt((p.cur + 1) / (p.base + 1)) * (0.85 + 0.3 * hu)
        req = (14000 + auto + users_active * 42 * hu + eph_att * 40 + (creates + deletes) * 32) * noise_req()
        api_cap = api_nodes * 60000.0
        u_hist.append(req / api_cap)
        # ------------------------------------------------ network (Mbps)
        nin = nout = 0.0
        for p in P:
            if p.cur <= 0:
                continue
            sc = p.net * (p.cur / max(1.0, p.base)) ** 0.9
            k = p.kind
            if k == 'consumer':
                c = cons[h]
                nin += sc * c * 0.55
                nout += sc * c * 1.0
            elif k in ('web', 'platform'):
                c = 0.25 + 0.75 * hu
                nin += sc * c * 0.6
                nout += sc * c * 0.9
            elif k in ('batch', 'data'):
                c = 0.3 + 0.7 * batch[h] + (0.2 * hu if k == 'data' else 0)
                nin += sc * c * 1.0
                nout += sc * c * 0.4
            else:
                c = 0.2 + 0.8 * hu
                nin += sc * c * 0.7
                nout += sc * c * 0.6
        nin += 120 + eph_now * 3.0 + users_active * hu * 0.35
        nout += 140 + 750 * BATCH[dt.hour] * (disk_used / 250.0) * (1.0 if dt.weekday() != 6 else 1.6) + users_active * hu * 0.25
        # ------------------------------------------------ record
        A['thr'][h] = thr
        A['ram_total'][h] = ram
        A['nup'][h] = nup
        A['usable'][h] = usable
        A['mf'][h] = mf
        A['rm'][h] = rm
        A['rc'][h] = rc
        A['pf'][h] = pf_s
        A['alloc_ram'][h] = alloc_ram + eph_now * 8
        A['alloc_vcpu'][h] = alloc_vcpu + eph_now * 4
        A['vms'][h] = sum(p.cur for p in P)
        A['eph'][h] = eph_now
        A['eph_att'][h] = eph_att
        A['creates'][h] = creates + eph_att
        A['deletes'][h] = deletes + eph_att
        A['users'][h] = users_active
        A['req_base'][h] = req
        A['api_cap'][h] = api_cap
        A['disk_used'][h] = disk_used
        A['disk_total'][h] = ceph_total
        A['n_osd'][h] = n_osd
        A['net_in'][h] = nin * noise_net_i()
        A['net_out'][h] = nout * noise_net_o()
        A['nvh'][h] = nvh
        A['qden'][h] = qden
        A['nearq'][h] = [(p, p.cur, p.q_inst) for p in nearq]
        A['api_nodes'][h] = api_nodes
        rm_hist.append(rm)
        # per-class allocated vCPU (for utilisation in pass 2)
        if h % 1 == 0:
            cls = defaultdict(float)
            for p in P:
                if p.cur:
                    cls[p.kind if p.kind != 'ml' else 'ml:' + p.pid] += p.cur * p.vcpu
            A['cls'][h] = dict(cls)
        if h % 24 == 0:
            SNAP.append({p.pid: (p.cur, p.q_inst) for p in P if p.cur > 0})
    W.A, W.changes, W.host_failures, W.ceph_events, W.api_events = A, changes, host_failures, ceph_events, api_events
    return A


# ================================================================= events ===
class Ev:
    __slots__ = ('id', 'etype', 'kind', 'start', 'end', 'pre', 'rec', 'eff', 'emit', 'ctx', 'services', 'cause',
                 'desc', 'shape', 'hosts', 'impact')

    def __init__(self, etype, start, end, **kw):
        self.id = None
        self.etype, self.start, self.end = etype, start, end
        self.kind = kw.get('kind', 'incident')
        self.pre = kw.get('pre')
        self.rec = kw.get('rec', end)
        self.eff = kw.get('eff', {})
        self.emit = kw.get('emit', [])
        self.ctx = kw.get('ctx', {})
        self.services = kw.get('services', '')
        self.cause = kw.get('cause', '')
        self.desc = kw.get('desc', '')
        self.shape = kw.get('shape', 'flat')
        self.hosts = kw.get('hosts', '')
        self.impact = {}


GW = {
    'timeout': {'nova_compute': .35, 'nova_api': .15, 'nova_scheduler': .15, 'neutron': .2, 'cinder': .1, 'keystone': .05},
    'db_connection': {'nova_api': .3, 'neutron': .25, 'keystone': .15, 'cinder': .15, 'nova_scheduler': .15},
    'auth_failure': {'keystone': .78, 'nova_api': .09, 'neutron': .07, 'cinder': .06},
    'network_error': {'neutron': .65, 'nova_compute': .35},
    'scheduler_error': {'nova_scheduler': 1.0},
    'io_error': {'cinder': .6, 'nova_compute': .4},
    'resource_exhausted': None, 'quota_exceeded': None, 'quota_pressure': None,
    'slow_response': {'nova_compute': .3, 'neutron': .25, 'nova_api': .15, 'keystone': .1, 'cinder': .12, 'nova_scheduler': .08},
    'memory_pressure': {'nova_compute': .8, 'nova_scheduler': .2},
    'connection_pool_warn': {'nova_api': .3, 'neutron': .3, 'keystone': .15, 'cinder': .1, 'nova_scheduler': .15},
    'scheduler_degradation': {'nova_scheduler': 1.0},
    'disk_io_degradation': {'cinder': .6, 'nova_compute': .4},
    'cascade_indicator': {'nova_compute': .35, 'neutron': .33, 'nova_scheduler': .12, 'cinder': .1, 'keystone': .04, 'nova_api': .06},
}


def pick_hours(r, weights, n, min_gap, taken, avoid=None):
    """weighted sampling of n start hours, with spacing constraints"""
    cum, s = [], 0.0
    for w in weights:
        s += max(0.0, w)
        cum.append(s)
    out = []
    tries = 0
    while len(out) < n and tries < 5000:
        tries += 1
        x = r.random() * s
        h = bisect_right(cum, x)
        h = min(h, NH - 1)
        if any(abs(h - o) < min_gap for o in out):
            continue
        if any(abs(h - o) < 12 for o in taken):
            continue
        if avoid and avoid(h):
            continue
        out.append(h)
    taken.extend(out)
    return sorted(out)


def build_events(W, cal):
    r = random.Random(SEED + 2)
    A = W.A
    human = cal['human']
    EV = []
    taken = []
    ctl_ips = ['10.40.0.11', '10.40.0.12', '10.40.0.13']

    def mins(h):
        return 60.0 * h + r.uniform(0, 59.5)

    def hosts_at(m):
        return [hs for hs in W.hosts if hs.add < m and hs.rem > m and not any(d0 <= m < d1 for d0, d1 in hs.down)]

    u = [A['req_base'][h] / A['api_cap'][h] for h in range(NH)]
    # --- DB capacity: pool tuning after the first Galera incident (decided below)
    W.db_cap = [230000.0] * NH

    # ---------------- fixed: release upgrade 2024.1 -> 2025.1 (Saturday night)
    up_s = MIN(datetime(2025, 10, 11, 22, 30))
    up_e = MIN(datetime(2025, 10, 12, 4, 40))
    EV.append(Ev('release_upgrade', up_s, up_e, kind='maintenance', rec=up_e + 6 * 60,
                 eff=dict(err=4.5, lat=320, eph=0.6, req=0.1),
                 emit=[('main', 'cascade_indicator', 'WARNING', 650, 'upgrade', None),
                       ('main', 'timeout', 'ERROR', 120, 'upgrade', None),
                       ('main', 'db_connection', 'ERROR', 45, 'upgrade', None),
                       ('main', 'network_error', 'ERROR', 60, 'upgrade', None),
                       ('main', 'db_connection', 'CRITICAL', 1.6, 'upgrade', None),
                       ('main', 'timeout', 'CRITICAL', 0.6, 'upgrade', None),
                       ('rec', 'slow_response', 'WARNING', 45, 'gen', None),
                       ('rec', 'cascade_indicator', 'WARNING', 60, 'gen', None)],
                 services='all control plane, nova-compute, neutron agents',
                 cause='Planned upgrade OpenStack 2024.1 (Caracal) -> 2025.1 (Epoxy): DB migrations, rolling restarts',
                 desc='Change window CHG: release upgrade; API partially unavailable during DB contract/migrations'))
    taken += [int(up_s // 60)]
    # post-upgrade regression (RPC version pin left on conductors)
    rg_s = MIN(datetime(2025, 10, 13, 9, 10))
    rg_e = MIN(datetime(2025, 10, 14, 18, 25))
    EV.append(Ev('post_upgrade_rpc_regression', rg_s, rg_e, rec=rg_e + 90,
                 eff=dict(err=0.35, lat=45, eph=0.05),
                 emit=[('main', 'timeout', 'ERROR', 22, 'regress', {'nova_scheduler': 1.0}),
                       ('main', 'scheduler_error', 'ERROR', 7, 'regress', None),
                       ('main', 'slow_response', 'WARNING', 18, 'regress', {'nova_scheduler': 1.0})],
                 services='nova-conductor, nova-compute',
                 cause='compute RPC version pin ([upgrade_levels] compute=auto) cached on 2 conductors; build requests to '
                       'upgraded computes time out intermittently until conductors restarted',
                 desc='Post-upgrade regression: intermittent build timeouts'))
    taken += [int(rg_s // 60)]
    # ---------------- fixed: internal TLS certificate expiry (keystone internal endpoint)
    tl_s = MIN(datetime(2026, 2, 17, 8, 41, 12))
    tl_e = MIN(datetime(2026, 2, 17, 10, 6))
    EV.append(Ev('tls_cert_expiry', tl_s, tl_e, rec=tl_e + 35,
                 eff=dict(err=44, lat=260, req=0.85, eph=0.95),
                 emit=[('main', 'auth_failure', 'ERROR', 2900, 'tls', {'nova_api': .34, 'neutron': .28, 'cinder': .12,
                                                                    'nova_scheduler': .12, 'keystone': .14}),
                       ('main', 'network_error', 'ERROR', 520, 'tls', {'nova_compute': .55, 'neutron': .45}),
                       ('main', 'cascade_indicator', 'WARNING', 90, 'gen', None),
                       ('rec', 'auth_failure', 'ERROR', 260, 'tls', {'nova_api': .5, 'neutron': .5})],
                 services='keystone (internal endpoint) -> all services using keystonemiddleware',
                 cause='Internal certificate for keystone-int.cloud.internal expired at 08:41; renewal job had failed silently. '
                       'Fixed by deploying renewed cert and reloading haproxy',
                 desc='SEV: token validation fails for all services'))
    taken += [int(tl_s // 60)]

    # ---------------- monthly maintenance windows (rolling patching)
    for w0, w1 in W.maint:
        EV.append(Ev('maintenance_window', w0, w1, kind='maintenance', rec=w1 + 60,
                     eff=dict(err=0.35, lat=25),
                     emit=[('main', 'cascade_indicator', 'WARNING', r.uniform(70, 160), 'maint', None),
                           ('main', 'timeout', 'ERROR', r.uniform(3, 10), 'gen', None)],
                     services='nova-compute, neutron-openvswitch-agent (rolling)',
                     cause='Monthly OS patching: computes drained and rebooted in batches of ~8%',
                     desc='Planned maintenance window'))

    # ---------------- hardware host failures (from pass 1)
    for hf in W.host_failures:
        hs = hf['host']
        st = hf['start']
        nvm = max(4, int(round(A['vms'][int(st // 60)] / max(1, A['nup'][int(st // 60)]) * r.uniform(0.7, 1.3))))
        evac = r.uniform(70, 190)
        pre = st - r.uniform(60, 420) if r.random() < 0.4 else None
        emit = [('main', 'cascade_indicator', 'WARNING', 55, 'hostdown', None),
                ('main', 'timeout', 'ERROR', 18, 'hostdown', None),
                ('main', 'io_error', 'ERROR', 9, 'hostdown', None),
                ('main', 'scheduler_error', 'ERROR', 6, 'hostdown', None)]
        if pre:
            emit.append(('pre', 'io_error', 'ERROR', r.uniform(3, 9), 'hw', {'nova_compute': 1.0}))
            emit.append(('pre', 'timeout', 'ERROR', r.uniform(2, 5), 'hw', {'nova_compute': 1.0}))
        EV.append(Ev('compute_host_failure', st, st + evac, pre=pre, rec=st + evac + 30,
                     eff=dict(err=0.25, lat=10, vmdown=nvm),
                     emit=emit, ctx={'host': hs}, hosts=hs.name,
                     services='nova-compute', cause=hf['cause'] + '; instances evacuated to other hosts',
                     desc='%s down, %d instances evacuated; host back in service after %.0f h' %
                          (hs.name, nvm, (hf['end'] - st) / 60)))
        taken.append(int(st // 60))

    # ---------------- Ceph expansions -> rebalancing
    for m, total, nosd in W.ceph_events:
        dur = r.uniform(44, 86) * 60
        EV.append(Ev('ceph_rebalance', m + 60, m + 60 + dur, kind='degradation', rec=m + 60 + dur + 240,
                     eff=dict(lat=35, err=0.05),
                     emit=[('main', 'disk_io_degradation', 'WARNING', r.uniform(45, 90), 'rebal', {'cinder': .7, 'nova_compute': .3}),
                           ('main', 'slow_response', 'WARNING', 14, 'rebal', {'cinder': .6, 'nova_compute': .4}),
                           ('main', 'io_error', 'ERROR', 1.6, 'rebal', None)],
                     services='ceph, cinder-volume, nova-compute (rbd)',
                     cause='New OSD hosts added (cluster now %.0f TB usable, %d OSDs); backfill/rebalance' % (total, nosd),
                     desc='Ceph rebalancing after expansion'))

    # ---------------- random incidents from state-dependent hazards
    dbu = [A['req_base'][h] / W.db_cap[h] for h in range(NH)]
    ceph_u = [A['disk_used'][h] / A['disk_total'][h] for h in range(NH)]

    def biz_start(h):
        return 0.15 + human[h]

    # API floods (misbehaving clients) first, because they raise DB pressure
    floods = []
    for h in pick_hours(r, [biz_start(h) * (1 if h > 300 else 0) for h in range(NH)], 4, 24 * 40, taken):
        st = mins(h)
        dur = r.uniform(2, 11) * DAYM
        p = r.choice([p for p in W.projects if W.snap[h // 24].get(p.pid, (0, 0))[0] > 3 and p.kind in ('platform', 'ci', 'web', 'data')])
        add = r.uniform(35000, 85000)
        shape = r.choice(['flat', 'business'])
        ev = Ev('api_flood', st, st + dur, kind='degradation', rec=st + dur + 30, shape=shape,
                eff=dict(reqabs=add),
                emit=[('main', 'slow_response', 'WARNING', 6, 'load', {'nova_api': .6, 'neutron': .4})],
                ctx={'proj': p}, services='nova-api, neutron-server, keystone',
                cause='Misbehaving client in project %s (%s) polling /servers/detail and /ports in a tight loop; '
                      'stopped after per-project rate limit was applied' % (p.name, p.svc_name),
                desc='API request flood (+%.0fk req/h)' % (add / 1000))
        EV.append(ev)
        floods.append(ev)
    flood_add = [0.0] * NH
    for ev in floods:
        for h in range(int(ev.start // 60), min(NH, int(ev.end // 60) + 1)):
            f = overlap(60 * h, 60 * h + 60, ev.start, ev.end) / 60
            sh = 1.0 if ev.shape == 'flat' else (0.15 + 0.85 * human[h])
            flood_add[h] += ev.eff['reqabs'] * f * sh
    # Galera / DB pool exhaustion: hazard ~ DB pressure^4. After the recurring incidents the team
    # tunes the DB pools (problem management) -> DB capacity up, no further pool-exhaustion incidents.
    gal_w = [max(0.0, (A['req_base'][h] + flood_add[h]) / W.db_cap[h] - 0.55) ** 4 for h in range(NH)]
    cand = pick_hours(r, gal_w, 4, 24 * 25, [])
    gal_hours = cand[:2]
    tune_at = None
    if len(gal_hours) == 2:
        d = TT(gal_hours[1]) + timedelta(days=3)
        while not is_bizday(d.date()):
            d += timedelta(days=1)
        tune_at = MIN(d.replace(hour=11, minute=20))
        for h in range(int(tune_at // 60), NH):
            W.db_cap[h] = 345000.0
        W.changes.append(dict(etype='db_pool_tuning', start=tune_at, end=tune_at + 45,
                              desc='Problem mgmt after repeated pool-exhaustion incidents: oslo.db max_pool_size 10->30, '
                                   'max_overflow 20->60; galera max_connections 4096->8192',
                              services='nova, neutron, keystone, cinder, placement, galera'))
        # after tuning only a different failure mode (node desync during SST) can still exhaust pools
        w2 = [(0.0 if h < tune_at / 60 + 24 * 14 else
               max(0.0, (A['req_base'][h] + flood_add[h]) / W.db_cap[h] - 0.35) ** 4) for h in range(NH)]
        if sum(w2) > 0:
            gal_hours += pick_hours(r, w2, 1, 24 * 25, [])
    taken.extend(gal_hours)
    W.tune_at = tune_at if tune_at else 1e12
    for h in gal_hours:
        st = mins(h)
        dur = r.uniform(15, 105)
        s = r.uniform(0.45, 1.0)
        pre = st - r.uniform(90, 330) if r.random() < 0.85 else None
        EV.append(Ev('galera_pool_exhaustion', st, st + dur, pre=pre, rec=st + dur + r.uniform(20, 60),
                     eff=dict(err=r.uniform(3, 11) * s, lat=r.uniform(500, 1700) * s, req=0.2 * s, eph=0.3 * s),
                     emit=[('pre', 'connection_pool_warn', 'WARNING', r.uniform(40, 120), 'galera', None),
                           ('pre', 'slow_response', 'WARNING', r.uniform(20, 70), 'galera', None),
                           ('pre', 'db_connection', 'ERROR', r.uniform(3, 9), 'galera', None),
                           ('main', 'db_connection', 'ERROR', r.uniform(300, 1100) * s, 'galera', None),
                           ('main', 'timeout', 'ERROR', r.uniform(40, 140) * s, 'gen', None),
                           ('main', 'connection_pool_warn', 'WARNING', r.uniform(200, 480) * s, 'galera', None),
                           ('main', 'slow_response', 'WARNING', r.uniform(150, 380) * s, 'galera', None),
                           ('main', 'cascade_indicator', 'WARNING', r.uniform(10, 40), 'galera', None),
                           ('main', 'db_connection', 'CRITICAL', r.uniform(0, 3), 'galera', None),
                           ('rec', 'db_connection', 'ERROR', 40, 'galera', None),
                           ('rec', 'connection_pool_warn', 'WARNING', 60, 'galera', None)],
                     services='galera, nova-api, neutron-server, keystone, cinder-api, placement',
                     cause=('Galera node ctl-0%d desynced (wsrep_local_state=Donor) during SST; remaining nodes overloaded' % r.randint(1, 3)
                            if (W.tune_at < 1e11 and st > W.tune_at) else
                            r.choice(['Connection pool exhaustion under peak API load; galera wsrep flow-control on ctl-0%d' % r.randint(1, 3),
                                      'Long-running DELETE on nova.instance_actions_events (archive job) held locks; pools exhausted'])),
                     desc='Database connection pool exhaustion'))

    # RabbitMQ partitions: hazard ~ API utilisation^2 (+ post-maintenance)
    rab_w = [(0.3 + u[h] ** 2) for h in range(NH)]
    for w0, w1 in W.maint:
        for h in range(int(w1 // 60), min(NH, int(w1 // 60) + 48)):
            rab_w[h] *= 2.5
    for h in pick_hours(r, rab_w, 5, 24 * 30, taken):
        st = mins(h)
        dur = r.uniform(22, 150)
        s = r.uniform(0.4, 1.0)
        node = r.randint(0, 2)
        pre = st - r.uniform(60, 240) if r.random() < 0.45 else None
        EV.append(Ev('rabbitmq_partition', st, st + dur, pre=pre, rec=st + dur + r.uniform(30, 90),
                     eff=dict(err=r.uniform(4, 15) * s, lat=r.uniform(700, 2500) * s, req=0.25 * s, eph=0.5 * s),
                     emit=[('pre', 'cascade_indicator', 'WARNING', r.uniform(15, 45), 'rabbit', None),
                           ('pre', 'connection_pool_warn', 'WARNING', r.uniform(8, 25), 'rabbit', None),
                           ('main', 'timeout', 'ERROR', r.uniform(250, 850) * s, 'rabbit', None),
                           ('main', 'network_error', 'ERROR', r.uniform(150, 480) * s, 'rabbit', None),
                           ('main', 'cascade_indicator', 'WARNING', r.uniform(200, 650) * s, 'rabbit', None),
                           ('main', 'scheduler_error', 'ERROR', r.uniform(10, 35) * s, 'rabbit', None),
                           ('main', 'slow_response', 'WARNING', r.uniform(40, 120) * s, 'rabbit', None),
                           ('main', 'timeout', 'CRITICAL', r.uniform(0, 4), 'rabbit', None),
                           ('rec', 'cascade_indicator', 'WARNING', 150, 'rabbit', None),
                           ('rec', 'timeout', 'ERROR', 50, 'rabbit', None)],
                     ctx={'ctlip': ctl_ips[node], 'ctl': 'ctl-0%d' % (node + 1)},
                     services='rabbitmq -> nova, neutron, cinder RPC',
                     cause=r.choice(['RabbitMQ network partition: ctl-0%d isolated (pause_minority), clients failed over' % (node + 1),
                                     'RabbitMQ memory high watermark on ctl-0%d (unacked messages in notifications queue)' % (node + 1),
                                     'RabbitMQ node ctl-0%d crashed (Erlang VM OOM) and rejoined cluster' % (node + 1)]),
                     desc='Message bus disruption: RPC timeouts across services', hosts='ctl-0%d' % (node + 1)))

    # Ceph OSD failure / slow ops: hazard ~ fill level
    cw = [0.4 + ceph_u[h] for h in range(NH)]
    for h in pick_hours(r, cw, 6, 24 * 25, taken):
        st = mins(h)
        dur = r.uniform(90, 560)
        s = r.uniform(0.4, 1.0)
        pre = st - r.uniform(30, 180) if r.random() < 0.65 else None
        osd = r.randint(0, int(A['n_osd'][h]) - 1)
        EV.append(Ev('ceph_slow_ops', st, st + dur, pre=pre, rec=st + dur + r.uniform(120, 360),
                     eff=dict(err=r.uniform(0.4, 2.2) * s, lat=r.uniform(60, 230) * s),
                     emit=[('pre', 'disk_io_degradation', 'WARNING', r.uniform(20, 70), 'ceph', None),
                           ('main', 'disk_io_degradation', 'WARNING', r.uniform(120, 420) * s, 'ceph', None),
                           ('main', 'io_error', 'ERROR', r.uniform(30, 170) * s, 'ceph', None),
                           ('main', 'slow_response', 'WARNING', r.uniform(20, 60) * s, 'ceph', None),
                           ('main', 'timeout', 'ERROR', r.uniform(5, 20) * s, 'ceph', {'cinder': 1.0}),
                           ('main', 'io_error', 'CRITICAL', r.uniform(0, 1.2), 'ceph', None),
                           ('rec', 'disk_io_degradation', 'WARNING', 60, 'rebal', None)],
                     ctx={'osd': osd, 'stor': 'stor-%02d' % (osd // 12 + 1)},
                     services='ceph, cinder-volume, cinder-backup, nova-compute (rbd)',
                     cause=r.choice(['osd.%d on stor-%02d flapping (failing SSD, high latency) then marked out; recovery' % (osd, osd // 12 + 1),
                                     'Network congestion on Ceph cluster network (bonded link degraded on stor-%02d)' % (osd // 12 + 1),
                                     'Deep-scrub storm combined with peak backup window']),
                     desc='Ceph slow ops: volume operations failing/slow', hosts='stor-%02d' % (osd // 12 + 1)))

    # keystone memcached failure
    for h in pick_hours(r, [biz_start(h) for h in range(NH)], 3, 24 * 60, taken):
        st = mins(h)
        dur = r.uniform(25, 170)
        s = r.uniform(0.5, 1.0)
        node = r.randint(0, 2)
        pre = st - r.uniform(30, 90) if r.random() < 0.3 else None
        EV.append(Ev('keystone_cache_failure', st, st + dur, pre=pre, rec=st + dur + 30,
                     eff=dict(err=r.uniform(0.8, 4) * s, lat=r.uniform(120, 420) * s),
                     emit=[('pre', 'slow_response', 'WARNING', r.uniform(15, 50), 'memcache', {'keystone': 1.0}),
                           ('main', 'auth_failure', 'ERROR', r.uniform(150, 650) * s, 'memcache', None),
                           ('main', 'timeout', 'ERROR', r.uniform(40, 150) * s, 'memcache', {'keystone': .6, 'nova_api': .4}),
                           ('main', 'cascade_indicator', 'WARNING', r.uniform(30, 80), 'memcache', {'keystone': 1.0}),
                           ('main', 'slow_response', 'WARNING', r.uniform(100, 280) * s, 'memcache', {'keystone': 1.0}),
                           ('main', 'connection_pool_warn', 'WARNING', r.uniform(30, 90) * s, 'memcache', {'keystone': 1.0}),
                           ('main', 'timeout', 'CRITICAL', r.uniform(0, 1.5), 'memcache', None)],
                     ctx={'ctlip': ctl_ips[node]},
                     services='memcached, keystone, keystonemiddleware',
                     cause='memcached on ctl-0%d hung (connection limit reached); token cache misses overloaded keystone' % (node + 1),
                     desc='Keystone token validation failures/latency', hosts='ctl-0%d' % (node + 1)))

    # neutron OVS agent failures on a compute host
    for h in pick_hours(r, [0.5 + human[h] for h in range(NH)], 7, 24 * 20, taken):
        st = mins(h)
        dur = r.uniform(20, 140)
        s = r.uniform(0.4, 1.0)
        hs = r.choice(hosts_at(st))
        pre = st - r.uniform(15, 60) if r.random() < 0.5 else None
        EV.append(Ev('neutron_ovs_agent_failure', st, st + dur, pre=pre, rec=st + dur + 20,
                     eff=dict(err=r.uniform(0.3, 1.4) * s, lat=15, eph=0.12 * s),
                     emit=[('pre', 'slow_response', 'WARNING', r.uniform(10, 35), 'ovs', {'neutron': 1.0}),
                           ('main', 'network_error', 'ERROR', r.uniform(40, 190) * s, 'ovs', None),
                           ('main', 'cascade_indicator', 'WARNING', r.uniform(30, 90), 'ovs', {'neutron': 1.0}),
                           ('main', 'scheduler_error', 'ERROR', r.uniform(5, 18) * s, 'ovs', None),
                           ('main', 'scheduler_degradation', 'WARNING', r.uniform(8, 25) * s, 'ovs', None),
                           ('main', 'timeout', 'ERROR', r.uniform(5, 20) * s, 'ovs', {'nova_compute': .6, 'neutron': .4})],
                     ctx={'host': hs}, hosts=hs.name,
                     services='neutron-openvswitch-agent, nova-compute',
                     cause=r.choice(['ovsdb-server on %s stopped responding (OOM)' % hs.name,
                                     'neutron-openvswitch-agent on %s stuck in full resync after ovs-vswitchd restart' % hs.name]),
                     desc='Port binding failures on one hypervisor'))

    # L3 HA failover on network nodes
    for h in pick_hours(r, [1.0] * NH, 3, 24 * 60, taken):
        st = mins(h)
        dur = r.uniform(4, 22)
        nn = r.randint(1, 3)
        EV.append(Ev('l3_ha_failover', st, st + dur, rec=st + dur + 25,
                     eff=dict(err=r.uniform(0.4, 1.8), lat=40, net=-r.uniform(0.25, 0.6)),
                     emit=[('main', 'network_error', 'ERROR', r.uniform(120, 380), 'l3', {'neutron': 1.0}),
                           ('main', 'cascade_indicator', 'WARNING', r.uniform(60, 150), 'l3', {'neutron': 1.0}),
                           ('main', 'timeout', 'ERROR', r.uniform(10, 30), 'l3', {'neutron': 1.0}),
                           ('rec', 'network_error', 'ERROR', 30, 'l3', {'neutron': 1.0})],
                     ctx={'netnode': 'net-%02d' % nn}, hosts='net-%02d' % nn,
                     services='neutron-l3-agent, keepalived, north-south traffic',
                     cause='net-%02d lost uplink (LACP renegotiation); keepalived VRRP failover of ~%d routers'
                           % (nn, r.randint(60, 180)),
                     desc='North-south network disruption'))

    # libvirt hangs on single hosts
    for h in pick_hours(r, [0.3 + human[h] + A['rc'][h] for h in range(NH)], 11, 24 * 10, taken):
        st = mins(h)
        dur = r.uniform(45, 230)
        hs = r.choice(hosts_at(st))
        pre = st - r.uniform(20, 90) if r.random() < 0.6 else None
        EV.append(Ev('libvirt_hang', st, st + dur, pre=pre, rec=st + dur + 15, kind='degradation',
                     eff=dict(err=r.uniform(0.08, 0.35), lat=8, eph=0.04),
                     emit=[('pre', 'slow_response', 'WARNING', r.uniform(15, 45), 'libvirt', {'nova_compute': 1.0}),
                           ('main', 'timeout', 'ERROR', r.uniform(20, 110), 'libvirt', None),
                           ('main', 'scheduler_error', 'ERROR', r.uniform(4, 20), 'libvirt', None),
                           ('main', 'cascade_indicator', 'WARNING', r.uniform(10, 40), 'libvirt', None),
                           ('main', 'scheduler_degradation', 'WARNING', r.uniform(5, 15), 'libvirt', None),
                           ('main', 'timeout', 'CRITICAL', r.uniform(0, 1.3), 'libvirt', None)],
                     ctx={'host': hs}, hosts=hs.name, services='libvirtd, nova-compute',
                     cause='libvirtd on %s deadlocked (%s); nova-compute restarted' %
                           (hs.name, r.choice(['qemu monitor stuck on blockjob', 'virtlogd fd leak', 'stuck domain shutdown'])),
                     desc='Hypervisor control path hung on one host'))

    # stale application credentials (401 storms from a client)
    for h in pick_hours(r, [biz_start(h) for h in range(NH)], 6, 24 * 30, taken):
        st = mins(h)
        dur = r.uniform(1, 9) * DAYM
        p = r.choice([p for p in W.projects if W.snap[h // 24].get(p.pid, (0, 0))[0] > 0 and p.kind in ('ci', 'platform', 'data', 'web', 'batch')])
        rate = r.uniform(30, 210)
        shape = 'flat' if r.random() < 0.5 else 'business'
        EV.append(Ev('stale_app_credential', st, st + dur, kind='degradation', shape=shape,
                     eff=dict(reqabs=rate * 1.2),
                     emit=[('main', 'auth_failure', 'ERROR', rate, 'cred', {'keystone': 1.0})],
                     ctx={'proj': p, 'acid': hex32(r), 'cip': '172.24.%d.%d' % (r.randint(0, 63), r.randint(2, 250))},
                     services='keystone',
                     cause='Expired application credential still used by %s automation (%s); fixed by rotating credential'
                           % (p.name, r.choice(['terraform pipeline', 'k8s cloud-controller-manager', 'backup script', 'gitlab runner autoscaler'])),
                     desc='Repeated 401 authentication failures from one client'))

    # subnet IP exhaustion for a project
    for h in pick_hours(r, [biz_start(h) * (1 if A['bizhour'][h] else 0.0) if 'bizhour' in A else biz_start(h) for h in range(NH)], 3, 24 * 60, taken):
        st = mins(h)
        dur = r.uniform(1, 3.5) * DAYM
        p = r.choice([p for p in W.projects if W.snap[h // 24].get(p.pid, (0, 0))[0] > 8])
        EV.append(Ev('subnet_ip_exhaustion', st, st + dur, kind='degradation', shape='business',
                     eff=dict(),
                     emit=[('main', 'resource_exhausted', 'ERROR', r.uniform(6, 30), 'ipx', {'neutron': .7, 'nova_compute': .3}),
                           ('main', 'network_error', 'ERROR', r.uniform(2, 8), 'gen', {'nova_compute': 1.0})],
                     ctx={'proj': p}, services='neutron (IPAM)',
                     cause='Tenant subnet of %s (/24) exhausted by leaked ports from autoscaling; subnet extended' % p.name,
                     desc='Port creation fails for one project'))

    # ---------------- order, ids
    EV.sort(key=lambda e: (e.pre if e.pre is not None else e.start))
    for i, e in enumerate(EV):
        e.id = 'EV-%04d' % (i + 1)
    W.flood_add = flood_add
    return EV


# ================================================================= pass 2 ===
def ts_fmt(m):
    dt = START + timedelta(microseconds=int(m * 60e6))
    return dt.strftime('%Y-%m-%d %H:%M:%S.') + '%03d' % (dt.microsecond // 1000)


class LogGen:
    def __init__(self, W, cal):
        self.W, self.cal = W, cal
        self.r = random.Random(SEED + 3)
        self.idx = defaultdict(list)
        for tpl in TEMPLATES:
            cat, lvl, prog, logger, ctx, inst, msg, tags = tpl
            for tg in tags:
                self.idx[(cat, lvl, tg)].append(tpl)
        self.cache = {}
        self.restarts_global = sorted([e.start for e in W.events if e.etype in ('release_upgrade',)] +
                                      [w0 + 60 for w0, _ in W.maint])
        self.restarts_host = defaultdict(list)
        for e in W.events:
            if e.etype in ('compute_host_failure', 'libvirt_hang') and 'host' in e.ctx:
                self.restarts_host[e.ctx['host'].name].append(e.end)

    def pid(self, host, prog, m):
        ep = bisect_right(self.restarts_global, m)
        if host in self.restarts_host:
            ep += bisect_right(self.restarts_host[host], m) * 7
        return 1000 + zlib.crc32(('%s|%s|%d' % (host, prog, ep)).encode()) % 3400000 // 100

    def candidates(self, cat, lvl, tag, gw):
        key = (cat, lvl, tag, id(gw))
        c = self.cache.get(key)
        if c is not None:
            return c
        lst = self.idx.get((cat, lvl, tag)) or self.idx.get((cat, lvl, 'gen')) or self.idx.get((cat, 'ERROR', tag))
        if not lst:
            raise KeyError((cat, lvl, tag))
        if gw:
            grp_n = Counter(PROG_GROUP[t[2]] for t in lst)
            ws = [gw.get(PROG_GROUP[t[2]], 0.0) / grp_n[PROG_GROUP[t[2]]] for t in lst]
            if sum(ws) <= 0:
                ws = [1.0] * len(lst)
        else:
            ws = [1.0] * len(lst)
        cum, s = [], 0.0
        for w in ws:
            s += w
            cum.append(s)
        c = (lst, cum, s)
        self.cache[key] = c
        return c


def run_pass2(W, cal, EV):
    A = W.A
    r = random.Random(SEED + 4)
    LG = LogGen(W, cal)
    rr = LG.r
    human, cons, batch = cal['human'], cal['cons'], cal['batch']
    os.makedirs(OUT, exist_ok=True)
    # events per hour
    bucket = defaultdict(list)
    for e in EV:
        s0 = e.pre if e.pre is not None else e.start
        for h in range(max(0, int(s0 // 60)), min(NH, int(e.rec // 60) + 1)):
            bucket[h].append(e)
    ctl_names = ['ctl-01', 'ctl-02', 'ctl-03']
    ctl_ips = ['10.40.0.11', '10.40.0.12', '10.40.0.13']
    net_nodes = ['net-01', 'net-02', 'net-03']
    api_ev = sorted(W.api_events)
    noise = {k: AR1(r, sd, phi) for k, sd, phi in [('cpu', 0.012, 0.8), ('mem', 0.002, 0.9), ('lat', 0.05, 0.6),
                                                   ('err', 0.25, 0.5), ('info', 0.02, 0.5), ('disk', 0.0008, 0.95)]}
    metrics_rows, lf_rows = [], []
    log_out = gzip.open(os.path.join(OUT, 'raw_logs.csv.gz'), 'wt', newline='', compresslevel=6)
    lw = csv.writer(log_out)
    lw.writerow(['timestamp', 'host', 'program', 'service_group', 'level', 'logger', 'category', 'event_id', 'raw_line'])
    total_lines = 0
    ev_hourly = defaultdict(lambda: defaultdict(float))  # per event: peak err etc.
    cpu_util_prev = 0.5
    for h in range(NH):
        a, b = 60.0 * h, 60.0 * h + 60.0
        dt = TT(h)
        hu, hr_ = human[h], dt.hour
        # ------------------------------------------- up hosts for this hour
        up = [hs for hs in W.hosts if up_frac(hs, a, b) > 0.5]
        nhost = len(up)
        # memory hot hosts (new hosts start empty, fill over ~3 weeks)
        wm = []
        for hs in up:
            age = (a - hs.add) / DAYM
            wm.append(hs.w_mem * (1 - 0.55 * math.exp(-max(0.0, age) / 9.0)))
        mw = sum(wm) / max(1, len(wm))
        # ------------------------------------------- event effects
        err_add = lat_add = reqf = reqabs = netf = ephf = vmdown = 0.0
        evs = bucket.get(h, [])
        phases = []
        for e in evs:
            fp = fm = fr = 0.0
            if e.pre is not None:
                ov = overlap(a, b, e.pre, e.start)
                if ov:
                    mid = (max(a, e.pre) + min(b, e.start)) / 2
                    fp = ov / 60 * (0.15 + 0.85 * (mid - e.pre) / max(1.0, e.start - e.pre))
            ov = overlap(a, b, e.start, e.end)
            sh = 1.0
            if e.shape == 'business':
                sh = 0.12 + 0.88 * hu
            if ov:
                fm = ov / 60 * sh
            ov = overlap(a, b, e.end, e.rec)
            if ov:
                mid = (max(a, e.end) + min(b, e.rec)) / 2
                fr = ov / 60 * (1 - (mid - e.end) / max(1.0, e.rec - e.end))
            phases.append((e, fp, fm, fr, sh))
            ef = e.eff
            err_add += ef.get('err', 0) * (fm + 0.3 * fr + 0.04 * fp)
            lat_add += ef.get('lat', 0) * (fm + 0.35 * fr + 0.12 * fp)
            reqf += ef.get('req', 0) * fm
            reqabs += ef.get('reqabs', 0) * fm
            netf += ef.get('net', 0) * fm
            ephf += ef.get('eph', 0) * fm
            vmdown += ef.get('vmdown', 0) * fm
        ephf = min(0.97, ephf)
        # ------------------------------------------- metrics
        thr, ram_tot = A['thr'][h], A['ram_total'][h]
        eph = A['eph'][h] * (1 - ephf)
        vms_long = A['vms'][h]
        vm_count = int(round(vms_long + eph - vmdown))
        # cpu busy threads
        cls = A['cls'][h]
        busy = 0.0
        bt = batch[h]
        cn = cons[h]
        for k, v in cls.items():
            if k.startswith('ml:'):
                ser = W.ml_burst.get(k[3:])
                u_ = 0.25 + 0.55 * (ser[h] if ser else 0)
            elif k == 'web':
                u_ = 0.10 + 0.24 * hu
            elif k == 'consumer':
                u_ = 0.09 + 0.30 * cn
            elif k == 'batch':
                u_ = 0.05 + 0.55 * bt
            elif k == 'data':
                u_ = 0.20 + 0.22 * bt + 0.10 * hu
            elif k == 'platform':
                u_ = 0.22 + 0.12 * hu + 0.05 * cn
            elif k == 'stg':
                u_ = 0.04 + 0.10 * hu
            elif k == 'dev':
                u_ = 0.03 + 0.10 * hu
            elif k == 'sandbox':
                u_ = 0.02 + 0.05 * hu
            else:
                u_ = 0.08 + 0.20 * hu
            busy += v * u_
        busy += eph * 4 * 0.55
        busy *= (1 - vmdown / max(1.0, vms_long)) * noise['cpu']()
        busy += 1.2 * A['nup'][h]
        vcpu_used = min(busy, thr * 0.985)
        cpu_util = vcpu_used / thr
        mem_used = (A['alloc_ram'][h] - (A['eph'][h] - eph) * 8 - vmdown * 12) * (0.905 + 0.012 * hu) * noise['mem']() \
            + 11.0 * A['nup'][h]
        mem_used = min(mem_used, ram_tot * 0.985)
        disk_used = A['disk_used'][h] * noise['disk']()
        disk_tot = A['disk_total'][h]
        req = (A['req_base'][h] + W.flood_add[h]) * (1 + reqf) + sum(
            e.eff.get('reqabs', 0) * fm for e, fp, fm, fr, sh in phases if e.etype == 'stale_app_credential')
        api_cap = A['api_cap'][h]
        uu = req / api_cap
        dbu = req / W.db_cap[h]
        base_lat = 66 + 0.011 * vm_count
        lat = base_lat * (1 + 0.3 * uu ** 2 + 6 * max(0.0, uu - 0.85) ** 2) * (1 + 0.8 * max(0.0, dbu - 0.75)) * noise['lat']()
        lat += lat_add
        err = (0.05 + 0.25 * max(0.0, uu - 0.6) ** 2 + 0.6 * max(0.0, dbu - 0.7) ** 2) * noise['err']() + err_add
        err = clamp(err, 0.005, 75.0)
        nin = A['net_in'][h] * (1 + netf)
        nout = A['net_out'][h] * (1 + netf)
        # ------------------------------------------- baseline log rates
        nvh = A['nvh'][h]
        nvh_tot = sum(nvh.values()) if nvh else 0
        attempts = A['creates'][h]
        rm = A['rm'][h]
        hot = [hs for hs, w in zip(up, wm) if rm * w / mw > 0.935]
        cpu_hot = sum(1 for hs in up if cpu_util * hs.w_cpu > 0.9)
        ceph_u = disk_used / disk_tot
        emits = []  # (count_rate, cat, lvl, tag, gw, ctx, eid, window(a,b), shape)
        E = emits.append
        E((0.45 + 6 * max(0.0, uu - 0.75), 'timeout', 'ERROR', 'gen', GW['timeout'], None))
        E((0.22 + 0.35 * (1 - hu) + 8 * max(0.0, dbu - 0.8), 'db_connection', 'ERROR', 'gen', GW['db_connection'], None))
        E((0.8 + 5.0 * hu * A['users'][h] / 500.0, 'auth_failure', 'ERROR', 'gen', GW['auth_failure'], None))
        E((0.3 + 0.004 * attempts, 'network_error', 'ERROR', 'gen', GW['network_error'], None))
        E((0.15 + 0.003 * attempts + 0.12 * nvh_tot, 'scheduler_error', 'ERROR', 'gen', GW['scheduler_error'], None))
        E((0.3 + 0.6 * BATCH[hr_] + 3 * max(0.0, ceph_u - 0.8), 'io_error', 'ERROR', 'gen', GW['io_error'], None))
        E((6.0 + 10 * uu + 35 * max(0.0, (lat - 105) / 100.0) + 0.6 * cpu_hot, 'slow_response', 'WARNING', 'gen', GW['slow_response'], None))
        E((3.0 + 6 * uu + 45 * max(0.0, dbu - 0.55) ** 2 + 25 * max(0.0, uu - 0.7) ** 2, 'connection_pool_warn', 'WARNING', 'gen',
           GW['connection_pool_warn'], None))
        E((0.8 + 0.01 * attempts + attempts * min(1.0, 0.6 * sigmoid((rm - 0.88) / 0.02)) + 1.4 * nvh_tot, 'scheduler_degradation', 'WARNING',
           'gen', GW['scheduler_degradation'], None))
        E((3.0 + 14 * BATCH[hr_] * (disk_used / 300.0) + 30 * sigmoid((ceph_u - 0.80) / 0.025), 'disk_io_degradation', 'WARNING',
           'gen', GW['disk_io_degradation'], None))
        if ceph_u > 0.78:
            E((1.0 + 6 * (ceph_u - 0.78) / 0.07, 'disk_io_degradation', 'WARNING', 'cephfull', {'cinder': 1.0}, None))
        if ceph_u > 0.9:
            E((3 * (ceph_u - 0.9) / 0.05, 'resource_exhausted', 'ERROR', 'cinderfull', {'cinder': 1.0}, None))
        E((1.5 + 0.0008 * nhost * 20, 'cascade_indicator', 'WARNING', 'gen', GW['cascade_indicator'], None))
        for hs in hot:
            E((1.6 * (0.5 + rm), 'memory_pressure', 'WARNING', 'gen', {'nova_compute': 1.0}, {'host': hs}))
        if hot or rm > 0.86:
            E((0.4 * len(hot) + 0.5 * nvh_tot, 'memory_pressure', 'WARNING', 'gen', {'nova_scheduler': 1.0}, None))
        # quota pressure (projects >= 85% of instance quota)
        for p, cur, q in A['nearq'][h]:
            E((0.55 * (0.2 + hu), 'quota_pressure', 'WARNING', 'quota', {'nova_api': .75, 'cinder': .15, 'neutron': .1},
               {'proj': p, 'qcur': cur, 'qlim': q}))
        # low-rate cinder/neutron quota denials
        E((0.12 + 0.2 * hu, 'quota_exceeded', 'ERROR', 'quotacinder', {'cinder': 1.0}, {'qrand': 1}))
        E((0.10 + 0.2 * hu, 'quota_exceeded', 'ERROR', 'quotaneutron', {'neutron': 1.0}, {'qrand': 1}))
        # -------------------------------------------- generate lines
        lines = []
        cnt = Counter()
        snap = W.snap[h // 24]
        if h % 24 == 0:
            actp = [p for p in W.projects if p.pid in snap]
            pcum, ps = [], 0.0
            for p in actp:
                ps += snap[p.pid][0] ** 0.8 + 1
                pcum.append(ps)

        def rnd_proj():
            return actp[min(len(actp) - 1, bisect_right(pcum, rr.random() * ps))]

        def make(m, cat, lvl, tag, gw, ctx, eid):
            lst, cum, s = LG.candidates(cat, lvl, tag, gw)
            tpl = lst[min(len(lst) - 1, bisect_right(cum, rr.random() * s))]
            _, _, prog, logger, cx, inst, msg, _ = tpl
            ctx = ctx or {}
            grp = PROG_GROUP[prog]
            ch = ctx.get('host')
            if prog in ('nova-compute',) or (prog == 'neutron-openvswitch-agent' and rr.random() < 0.85):
                hs = ch if ch is not None else (up[int(rr.random() * nhost)] if nhost else W.hosts[0])
                lhost = hs.name
            elif prog in ('neutron-l3-agent', 'neutron-dhcp-agent', 'neutron-openvswitch-agent'):
                lhost = ctx.get('netnode') or net_nodes[int(rr.random() * 3)]
                hs = ch if ch is not None else (up[int(rr.random() * nhost)] if nhost else W.hosts[0])
            else:
                if prog in ('nova-api', 'neutron-server', 'keystone', 'cinder-api', 'placement-api'):
                    n_api = A['api_nodes'][h]
                    k = int(rr.random() * n_api)
                    lhost = ctl_names[k] if k < 3 else 'api-%02d' % (k + 1)
                else:
                    lhost = ctl_names[int(rr.random() * 3)]
                hs = ch if ch is not None else (up[int(rr.random() * nhost)] if nhost else W.hosts[0])
            p = ctx.get('proj')
            if p is None and (cx == 'req' or '{proj' in msg or '{q_' in msg or '{net' in msg or '{router' in msg):
                if ctx.get('qrand') and A['nearq'][h]:
                    p = A['nearq'][h][int(rr.random() * len(A['nearq'][h]))][0]
                else:
                    p = rnd_proj()
            reqid = uuid4(rr)
            if cx == 'req':
                mem = p.members[int(rr.random() * len(p.members))] if p.members else None
                if mem is not None and rr.random() < 0.55 and mem.hired <= m < mem.left:
                    uid = mem.uid
                else:
                    uid = p.svc[int(rr.random() * len(p.svc))]
                cstr = '[None req-%s %s %s - - default default]' % (reqid, uid, p.pid)
            elif cx == 'sys':
                cstr = '[None req-%s - - - - - -]' % reqid
            else:
                cstr = '[-]'
            if p is not None and 'qcur' not in ctx:
                sc = snap.get(p.pid, (max(1, p.cur), p.q_inst))
                ctx = dict(ctx, qcur=sc[0], qlim=sc[1])
            F = Filler(rr, W, A, h, m, hs, p, ctx, nhost, ceph_u)
            body = msg.format_map(F) if '{' in msg else msg
            iid = F.get('inst') if inst else None
            if inst and iid is None:
                iid = F['inst']
            prefix = '[instance: %s] ' % iid if inst else ''
            ts = ts_fmt(m)
            pid = LG.pid(lhost, prog, m)
            line = '%s %d %s %s %s %s%s' % (ts, pid, lvl, logger, cstr, prefix, body)
            lines.append((m, ts, lhost, prog, grp, lvl, logger, cat, eid or '', line))
            cnt[(grp, cat, lvl)] += 1

        # baseline emissions: uniform in hour, but projects/NVH follow activity
        for rate, cat, lvl, tag, gw, ctx in emits:
            n = poisson(rate, rr)
            for _ in range(n):
                make(a + rr.random() * 60, cat, lvl, tag, gw, ctx, None)
        # quota denials (exact, per project) and NoValidHost (exact, per project)
        for p, k in (A['qden'][h] or {}).items():
            for _ in range(k):
                make(a + rr.random() * 60, 'quota_exceeded', 'ERROR', 'quota', {'nova_api': 1.0},
                     {'proj': p, 'qcur': p.q_inst, 'qlim': p.q_inst}, None)
        for p, k in (nvh or {}).items():
            for _ in range(k):
                mm = a + rr.random() * 60
                make(mm, 'resource_exhausted', 'ERROR', 'nvh', {'nova_scheduler': .85, 'nova_compute': .15}, {'proj': p}, None)
        # event emissions
        for e, fp, fm, fr, sh in phases:
            for ph, cat, lvl, rate, tag, gw in e.emit:
                if ph == 'pre':
                    if e.pre is None:
                        continue
                    w0, w1 = max(a, e.pre), min(b, e.start)
                elif ph == 'main':
                    w0, w1 = max(a, e.start), min(b, e.end)
                else:
                    w0, w1 = max(a, e.end), min(b, e.rec)
                if w1 <= w0:
                    continue
                if ph == 'pre':
                    mid = (w0 + w1) / 2
                    inten = 0.15 + 0.85 * (mid - e.pre) / max(1.0, e.start - e.pre)
                elif ph == 'rec':
                    mid = (w0 + w1) / 2
                    inten = 1 - (mid - e.end) / max(1.0, e.rec - e.end)
                else:
                    inten = sh * rr.uniform(0.75, 1.25)
                n = poisson(rate * inten * (w1 - w0) / 60.0, rr)
                for _ in range(n):
                    if ph == 'pre':
                        # linear ramp towards the incident
                        mm = e.pre + (e.start - e.pre) * math.sqrt(rr.uniform(((w0 - e.pre) / max(1, e.start - e.pre)) ** 2,
                                                                              ((w1 - e.pre) / max(1, e.start - e.pre)) ** 2))
                    elif ph == 'rec':
                        mm = w0 + (w1 - w0) * (1 - math.sqrt(rr.random()))
                    else:
                        mm = w0 + rr.random() * (w1 - w0)
                    make(mm, cat, lvl, tag, gw, e.ctx, e.id)
            ev_hourly[e.id]['err'] = max(ev_hourly[e.id]['err'], err if fm > 0 else 0)
            own = e.eff.get('err', 0) * (fm + 0.3 * fr)
            if e.etype in ('api_flood', 'stale_app_credential') and fm > 0:
                req0 = req - W.flood_add[h] * (1 + reqf) - (e.eff.get('reqabs', 0) * fm if e.etype == 'stale_app_credential' else 0)
                u0, d0 = req0 / api_cap, req0 / W.db_cap[h]
                own = max(0.0, (0.25 * max(0.0, uu - 0.6) ** 2 + 0.6 * max(0.0, dbu - 0.7) ** 2)
                          - (0.25 * max(0.0, u0 - 0.6) ** 2 + 0.6 * max(0.0, d0 - 0.7) ** 2))
            ev_hourly[e.id]['own'] = max(ev_hourly[e.id]['own'], own)
            ev_hourly[e.id]['lat'] = max(ev_hourly[e.id]['lat'], lat if fm > 0 else 0)
        lines.sort(key=lambda x: x[0])
        for x in lines:
            lw.writerow(x[1:])
        total_lines += len(lines)
        # ------------------------------------------- log features
        def g(grp):
            return sum(v for (gg, c, l), v in cnt.items() if gg == grp and l != 'WARNING')

        def c_(cat, warn=False):
            return sum(v for (gg, c, l), v in cnt.items() if c == cat and ((l == 'WARNING') == warn))
        total_err = sum(v for (gg, c, l), v in cnt.items() if l != 'WARNING')
        total_warn = sum(v for (gg, c, l), v in cnt.items() if l == 'WARNING')
        crit = sum(v for (gg, c, l), v in cnt.items() if l == 'CRITICAL')
        info = (1.25 * req + 26 * A['nup'][h] + 16 * A['creates'][h] + 14 * A['deletes'][h] + 45 * 3 + 2400) * noise['info']()
        total_log = int(round(info)) + total_err + total_warn
        lf_rows.append([dt.strftime('%Y-%m-%d %H:%M:%S'),
                        g('nova_api'), g('nova_compute'), g('nova_scheduler'), g('keystone'), g('neutron'), g('cinder'),
                        c_('timeout'), c_('db_connection'), c_('resource_exhausted'), c_('quota_exceeded'),
                        c_('auth_failure'), c_('network_error'), c_('scheduler_error'), c_('io_error'), crit,
                        c_('slow_response', True), c_('memory_pressure', True), c_('connection_pool_warn', True),
                        c_('scheduler_degradation', True), c_('quota_pressure', True), c_('disk_io_degradation', True),
                        c_('cascade_indicator', True), total_err, total_warn, total_log,
                        '%.8f' % (total_err / total_log)])
        metrics_rows.append([dt.strftime('%Y-%m-%d %H:%M:%S'), '%.2f' % vcpu_used, int(round(thr)),
                             '%.4f' % (100 * vcpu_used / thr), '%.2f' % mem_used, '%.1f' % ram_tot,
                             '%.4f' % (100 * mem_used / ram_tot), '%.3f' % disk_used, '%.1f' % disk_tot,
                             '%.4f' % (100 * disk_used / disk_tot), '%.1f' % req, '%.2f' % lat, '%.4f' % err,
                             '%.2f' % nin, '%.2f' % nout, vm_count])
        if h % 1000 == 0:
            print('  pass2 hour %d/%d  lines so far %d' % (h, NH, total_lines), flush=True)
    log_out.close()
    W.ev_hourly = ev_hourly
    W.total_lines = total_lines
    return metrics_rows, lf_rows


class Filler(dict):
    """lazy placeholder values, coherent with simulation state"""

    def __init__(self, r, W, A, h, m, hs, p, ctx, nhost, ceph_u):
        super().__init__()
        self.r, self.W, self.A, self.h, self.m, self.hs, self.p, self.ctx = r, W, A, h, m, hs, p, ctx
        self.nhost, self.ceph_u = nhost, ceph_u

    def __missing__(self, k):
        r, p, hs, ctx = self.r, self.p, self.hs, self.ctx
        v = None
        if k == 'host':
            v = hs.name
        elif k == 'rp':
            v = hs.rp
        elif k in ('inst', 'port', 'vol', 'bk', 'seg', 'conn', 'uuid'):
            v = uuid4(r)
        elif k == 'msgid':
            v = hex32(r)
        elif k == 'retry':
            v = r.choice([1, 1, 2, 4, 6, 8, 16, 32])
        elif k == 'ctlip':
            v = ctx.get('ctlip') or '10.40.0.1%d' % r.randint(1, 3)
        elif k == 'ctl':
            v = ctx.get('ctl') or 'ctl-0%d' % r.randint(1, 3)
        elif k == 'net':
            v = p.net_id if p else uuid4(r)
        elif k == 'router':
            v = p.router_id if p else uuid4(r)
        elif k == 'img':
            v = self.W.images[int(r.random() * len(self.W.images))]
        elif k == 'vni':
            v = r.randint(1001, 16000)
        elif k == 'cip':
            v = ctx.get('cip') or (p.cip if p and r.random() < 0.7 else '10.%d.%d.%d' % (r.choice([200, 201, 202]), r.randint(0, 255), r.randint(2, 250)))
        elif k == 'len':
            v = r.randint(400, 180000)
        elif k == 'rtime':
            v = '%.7f' % r.uniform(2.2, 28.0)
        elif k == 'secs':
            v = '%.2f' % (r.uniform(1.5, 40) if r.random() < 0.85 else r.uniform(40, 240))
        elif k == 'free':
            v = r.randint(900, 7900)
        elif k in ('fvcpu', 'fmb', 'fdisk', 'flavor'):
            vc, rm_ = (p.vcpu, p.ram) if p else r.choice([(2, 4), (4, 8), (4, 12), (8, 32)])
            self['fvcpu'], self['fmb'], self['fdisk'] = vc, rm_ * 1024, r.choice([20, 40, 80, 100])
            self['flavor'] = FLAVORS.get((vc, rm_), 'gp1.medium')
            v = self[k]
        elif k in ('mfree', 'mpct', 'mtot', 'swap', 'mused', 'mcap', 'ksm'):
            tot = hs.ram * 1024
            pct = r.uniform(1.2, 5.5)
            self['mtot'] = tot
            self['mfree'] = int(tot * pct / 100)
            self['mpct'] = '%.1f' % pct
            self['swap'] = r.randint(0, 9000)
            cap = (hs.ram - 16) * 1024
            self['mcap'] = cap
            self['mused'] = cap - r.randint(0, 12000)
            self['ksm'] = r.randint(200000, 4000000)
            v = self[k]
        elif k in ('btarget', 'bactual'):
            t = r.choice([4, 8, 12, 16, 32]) * 1024 * 1024
            self['btarget'], self['bactual'] = t, int(t * r.uniform(1.05, 1.3))
            v = self[k]
        elif k == 'projid':
            v = p.pid
        elif k.startswith('q_'):
            cur = ctx.get('qcur', p.cur)
            lim = max(1, ctx.get('qlim', p.q_inst))
            pct = int(round(100.0 * cur / lim))
            gb_u = int(cur * p.vol * 1024 * 0.9) + 100
            gb_l = int(gb_u / r.uniform(0.86, 0.99)) // 10 * 10 + 10
            ports_u = int(cur * 1.6) + 6
            ports_l = int(ports_u / r.uniform(0.86, 0.98)) + 1
            vals = dict(q_inst_u=cur, q_inst_l=lim, q_inst_p=pct, q_cores_u=cur * p.vcpu, q_cores_l=lim * p.vcpu,
                        q_ram_u=cur * p.ram * 1024, q_ram_l=lim * p.ram * 1024, q_gb_u=gb_u, q_gb_l=gb_l,
                        q_gb_p=int(100 * gb_u / gb_l), q_vol_l=max(10, int(cur * 1.5) // 10 * 10),
                        q_port_u=ports_u, q_port_l=ports_l, q_port_p=int(100 * ports_u / ports_l))
            self.update(vals)
            v = self[k]
        elif k == 'vsize':
            v = r.choice([50, 100, 200, 250, 500, 1000])
        elif k == 'svc':
            v = r.choice(['svc-backup', 'svc-%s' % (p.team if p else 'monitoring'), 'jenkins', 'svc-legacy-erp'])
        elif k == 'user':
            v = hex32(r)
        elif k == 'acid':
            v = ctx.get('acid') or hex32(r)
        elif k in ('pool', 'ovf'):
            tuned = self.m >= self.W.tune_at
            self['pool'], self['ovf'] = (30, 60) if tuned else (10, 20)
            v = self[k]
        elif k == 'ovfuse':
            v = r.randint(int(self['ovf'] * 0.6), self['ovf'])
        elif k == 'chk':
            v = self['pool'] + self['ovfuse']
        elif k in ('ncq', 'thq', 'nthq'):
            th = r.choice([20, 40, 80, 160, 320])
            self['thq'], self['ncq'], self['nthq'] = th, th + 1, th * 2
            v = self[k]
        elif k in ('mcin', 'mcmax'):
            self['mcmax'] = 10
            self['mcin'] = 10
            v = self[k]
        elif k == 'ncand':
            v = r.randint(0, 3)
        elif k == 'nhost':
            v = self.nhost
        elif k == 'nhost2':
            v = max(0, self.nhost - r.randint(0, 4))
        elif k == 'nhost3':
            v = r.randint(0, 3)
        elif k == 'attempt':
            v = r.choice([2, 3])
        elif k == 'fsid':
            v = self.W.fsid
        elif k in ('osd1', 'osd2'):
            n = int(self.A['n_osd'][self.h])
            o = ctx.get('osd')
            self['osd1'] = o if o is not None else r.randint(0, n - 1)
            self['osd2'] = r.randint(0, n - 1)
            v = self[k]
        elif k == 'stor':
            v = ctx.get('stor') or 'stor-%02d' % r.randint(1, 10)
        elif k == 'nslow':
            v = r.randint(3, 420)
        elif k == 'cephpct':
            v = '%.1f' % (100 * self.ceph_u)
        elif k in ('degobj', 'totobj', 'degpct', 'pgs'):
            tot = int(self.A['disk_used'][self.h] * 1e12 / 4.2e6)
            pct = r.uniform(0.4, 9.0)
            self['totobj'], self['degobj'], self['degpct'] = tot, int(tot * pct / 100), '%.3f' % pct
            self['pgs'] = r.randint(12, 380)
            v = self[k]
        elif k == 'mbps':
            v = '%.1f' % r.uniform(18, 95)
        elif k == 'lat_ms':
            v = '%.1f' % r.uniform(55, 900)
        elif k in ('hb', 'elapsed'):
            el = r.uniform(62, 1800)
            self['elapsed'] = '%.3f' % el
            self['hb'] = (START + timedelta(minutes=self.m - el / 60.0)).strftime('%Y-%m-%d %H:%M:%S')
            v = self[k]
        elif k in ('dead', 'nagents'):
            self['nagents'] = self.nhost + 9
            self['dead'] = r.randint(1, 3) if not ctx.get('host') else 1
            v = self[k]
        elif k == 'netnode':
            v = ctx.get('netnode') or 'net-0%d' % r.randint(1, 3)
        elif k == 'hexn':
            v = '%08x' % r.randint(0x1000, 0x9ffff)
        else:
            raise KeyError(k)
        self[k] = v
        return v


# ================================================================ outputs ===
def severity(e, imp_err, kind):
    if kind in ('maintenance',):
        return 'MAINT'
    if imp_err >= 15:
        return 'SEV1'
    if imp_err >= 3:
        return 'SEV2'
    if imp_err >= 0.8:
        return 'SEV3'
    return 'SEV4'


def detect_capacity_incidents(W, metrics):
    """emergent: hours where NoValidHost failures are frequent"""
    A = W.A
    fails = [sum(A['nvh'][h].values()) if A['nvh'][h] else 0 for h in range(NH)]
    out = []
    h = 0
    while h < NH:
        if fails[h] >= 6:
            s = h
            e = h
            gap = 0
            while e + 1 < NH and (fails[e + 1] >= 3 or gap < 20):
                if fails[e + 1] >= 3:
                    gap = 0
                else:
                    gap += 1
                e += 1
            e -= gap
            tot = sum(fails[s:e + 1])
            if tot >= 12:
                act = sum(1 for x in fails[s:e + 1] if x >= 3)
                out.append((s, e, tot, max(fails[s:e + 1]), max(A['rm'][s:e + 1]), act))
            h = e + 1
        else:
            h += 1
    return out


def main():
    t0 = time.time()
    print('calendar/world ...', flush=True)
    cal = build_calendar()
    W = build_world(cal)
    print('pass 1 (tenants, capacity, storage) ...', flush=True)
    A = pass1(W, cal)
    A['bizhour'] = cal['bizhour']
    print('  vm_scale=%.3f disk_scale=%.3f projects=%d hosts=%d (%.1fs)' %
          (W.vm_scale, W.disk_scale, len(W.projects), len(W.hosts), time.time() - t0), flush=True)
    print('events ...', flush=True)
    EV = build_events(W, cal)
    W.events = EV
    print('  %d events' % len(EV), flush=True)
    print('pass 2 (metrics + logs) ...', flush=True)
    metrics, lf = run_pass2(W, cal, EV)
    with open(os.path.join(OUT, 'metrics.csv'), 'w', newline='') as f:
        w = csv.writer(f)
        w.writerow(['timestamp', 'vcpu_used', 'vcpu_total', 'vcpu_usage_percent', 'memory_used_gb', 'memory_total_gb',
                    'memory_usage_percent', 'disk_used_tb', 'disk_total_tb', 'disk_usage_percent', 'api_requests_per_hour',
                    'api_latency_ms', 'error_rate_percent', 'network_in_mbps', 'network_out_mbps', 'vm_count'])
        w.writerows(metrics)
    with open(os.path.join(OUT, 'log_features.csv'), 'w', newline='') as f:
        w = csv.writer(f)
        w.writerow(['timestamp', 'nova_api_errors', 'nova_compute_errors', 'nova_scheduler_errors', 'keystone_errors',
                    'neutron_errors', 'cinder_errors', 'timeout_count', 'db_connection_count', 'resource_exhausted_count',
                    'quota_exceeded_count', 'auth_failure_count', 'network_error_count', 'scheduler_error_count',
                    'io_error_count', 'critical_count', 'slow_response_count', 'memory_pressure_count',
                    'connection_pool_warn_count', 'scheduler_degradation_count', 'quota_pressure_count',
                    'disk_io_degradation_count', 'cascade_indicator_count', 'total_errors', 'total_warning_count',
                    'total_log_count', 'error_log_ratio'])
        w.writerows(lf)
    # ---- events.csv (ground truth)
    rows = []
    for e in EV:
        imp = W.ev_hourly.get(e.id, {})
        perr = imp.get('err', 0.0)
        sev = severity(e, imp.get('own', 0.0) + 0.06, e.kind)
        if e.etype == 'compute_host_failure':
            sev = 'SEV3'  # tenant VMs down until evacuated
        if e.kind == 'degradation' and sev in ('SEV1', 'SEV2'):
            sev = 'SEV3'
        rows.append([e.id, e.etype, e.kind, sev, ts_fmt(e.pre)[:19] if e.pre is not None else '', ts_fmt(e.start)[:19],
                     ts_fmt(e.end)[:19], round((e.end - e.start)), e.services, e.hosts, e.cause, e.desc,
                     '%.2f' % perr, '%.0f' % imp.get('lat', 0.0)])
    caps = detect_capacity_incidents(W, metrics)
    for i, (s, e_, tot, mx, rmx, act) in enumerate(caps):
        rows.append(['CAP-%03d' % (i + 1), 'capacity_exhaustion', 'incident', 'SEV2' if tot >= 800 else 'SEV3', '',
                     TT(s).strftime('%Y-%m-%d %H:%M:%S'), TT(e_ + 1).strftime('%Y-%m-%d %H:%M:%S'), (e_ + 1 - s) * 60,
                     'nova-scheduler, placement', '', 'Compute RAM allocation at %.1f%% of usable capacity; %d builds failed '
                     'with NoValidHost (peak %d/h, %d affected hours, mostly business-hours CI/autoscaling peaks)' % (rmx * 100, tot, mx, act),
                     'Instance builds failing: no capacity', '', ''])
    for i, c in enumerate(sorted(W.changes, key=lambda x: x['start'])):
        rows.append(['CHG-%03d' % (i + 1), c['etype'], 'change', 'CHANGE', '', ts_fmt(c['start'])[:19], ts_fmt(c['end'])[:19],
                     round(c['end'] - c['start']), c['services'], '', '', c['desc'], '', ''])
    rows.sort(key=lambda x: x[5])
    with open(os.path.join(OUT, 'events.csv'), 'w', newline='') as f:
        w = csv.writer(f)
        w.writerow(['event_id', 'event_type', 'kind', 'severity', 'precursor_start', 'start', 'end', 'duration_min',
                    'affected_services', 'affected_hosts', 'root_cause', 'description', 'peak_error_rate_pct',
                    'peak_api_latency_ms'])
        w.writerows(rows)
    print('done: %d log lines, %d events (+%d capacity, %d changes) in %.0fs' %
          (W.total_lines, len(EV), len(caps), len(W.changes), time.time() - t0))


if __name__ == '__main__':
    main()
