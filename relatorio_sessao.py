#!/usr/bin/env python3
"""Relatório de desligamento do PC do Victor — aprovado em 26/12/2026.

Coletor de usuário, só leitura, sem sudo. Amostra durante a sessão:
temperatura CPU/GPU e RAM (pico e média), disco mais cheio e top 5
processos com CPU % (100% = um núcleo), RAM e GPU % (nvidia-smi pmon,
SM%; pode vir "-" para processos gráficos ociosos). Alertas do Hórus são lidos do log do vigia na finalização — o vigia
em si não é alterado.

Ao receber SIGTERM (desligamento/logout), grava o relatório em
~/Teto/relatorios/ (pasta compartilhada) e uma cópia local em
~/.local/state/relatorio-sessao/historico/. Se a sincronização não der
tempo, na próxima inicialização os relatórios pendentes são copiados
para a pasta compartilhada de novo.

Remoção: ~/relatorio-sessao-pacote/desinstalar.sh
"""
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

HOME = Path.home()
STATE_DIR = Path(os.environ.get(
    "RELATORIO_STATE_DIR",
    HOME / ".local" / "state" / "relatorio-sessao"))
SHARED_DIR = Path(os.environ.get(
    "RELATORIO_SHARED_DIR", HOME / "Teto" / "relatorios"))
VIGIA_LOG = HOME / ".local" / "state" / "vigia-pc" / "vigia.log"
SESSION_FILE = STATE_DIR / "sessao-atual.json"
HISTORY_DIR = STATE_DIR / "historico"
PENDING_DIR = STATE_DIR / "pendentes"
SUPPRESS_FILE = STATE_DIR / "sem-relatorio"
LOG_FILE = STATE_DIR / "relatorio.log"
LOG_MAX_BYTES = 256 * 1024
HISTORY_KEEP = 30

SAMPLE_SECS = 30        # temperatura + RAM
PROC_SECS = 60          # processos + GPU por processo
CLK_TCK = os.sysconf("SC_CLK_TCK")
PAGE = os.sysconf("SC_PAGE_SIZE")

DIAS = ["segunda-feira", "terça-feira", "quarta-feira", "quinta-feira",
        "sexta-feira", "sábado", "domingo"]


def log(msg):
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    try:
        if LOG_FILE.exists() and LOG_FILE.stat().st_size > LOG_MAX_BYTES:
            LOG_FILE.replace(LOG_FILE.with_suffix(".log.1"))
    except OSError:
        pass
    with LOG_FILE.open("a") as f:
        f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}\n")


# ---------- sensores (mesma leitura do vigia, sem alterá-lo) ----------

def cpu_temp():
    for hwmon in sorted(Path("/sys/class/hwmon").glob("hwmon*")):
        try:
            name = (hwmon / "name").read_text().strip()
        except OSError:
            continue
        if name not in ("k10temp", "coretemp", "zenpower"):
            continue
        for label_file in sorted(hwmon.glob("temp*_label")):
            if label_file.read_text().strip() in ("Tctl", "Package id 0"):
                raw = label_file.with_name(
                    label_file.name.replace("_label", "_input"))
                return int(raw.read_text()) / 1000.0
        first = hwmon / "temp1_input"
        if first.exists():
            return int(first.read_text()) / 1000.0
    return None


def gpu_temp():
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=temperature.gpu",
             "--format=csv,noheader"],
            capture_output=True, text=True, timeout=10)
        return float(out.stdout.strip().splitlines()[0])
    except (OSError, ValueError, IndexError, subprocess.TimeoutExpired):
        return None


def ram_used_gib():
    info = {}
    for line in Path("/proc/meminfo").read_text().splitlines():
        parts = line.split()
        if len(parts) >= 2:
            info[parts[0].rstrip(":")] = int(parts[1])  # KiB
    total = info.get("MemTotal", 0)
    avail = info.get("MemAvailable", 0)
    return (total - avail) / 1048576.0, total / 1048576.0


PSEUDO_FS = {"tmpfs", "devtmpfs", "squashfs", "overlay", "proc", "sysfs",
             "cgroup", "cgroup2", "devpts", "mqueue", "debugfs",
             "tracefs", "securityfs", "pstore", "bpf", "configfs",
             "fusectl", "hugetlbfs", "autofs", "binfmt_misc", "efivarfs",
             "ramfs", "nsfs", "fuse.gvfsd-fuse", "fuse.portal"}


def fullest_disk():
    """(mount, pct, livre_gb) do disco real mais cheio."""
    seen, best = set(), None
    for line in Path("/proc/mounts").read_text().splitlines():
        parts = line.split()
        if len(parts) < 3:
            continue
        dev, mount, fstype = parts[0], parts[1].replace("\\040", " "), parts[2]
        if fstype in PSEUDO_FS or dev in seen:
            continue
        if mount.startswith(("/snap", "/var/snap", "/boot")):
            continue
        seen.add(dev)
        label = None
        try:
            for link in Path("/dev/disk/by-label").iterdir():
                if os.path.realpath(link) == os.path.realpath(dev):
                    label = link.name
                    break
        except OSError:
            pass
        try:
            st = os.statvfs(mount)
        except OSError:
            continue
        total = st.f_blocks * st.f_frsize
        if not total:
            continue
        pct = 100.0 * (total - st.f_bavail * st.f_frsize) / total
        free_gb = st.f_bavail * st.f_frsize / 1e9
        if best is None or pct > best[1]:
            best = (label or ("raiz" if mount == "/" else mount),
                    pct, free_gb)
    return best


def proc_pss(entry, rss_fallback):
    """PSS do processo (memória proporcional); RSS se indisponível."""
    try:
        for line in (entry / "smaps_rollup").read_text().splitlines():
            if line.startswith("Pss:"):
                return int(line.split()[1]) * 1024
    except (OSError, ValueError, IndexError):
        pass
    return rss_fallback


def proc_snapshot():
    """{pid: (nome, ticks_cpu, pss_bytes)}; ignora threads do kernel."""
    snap = {}
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            stat = (entry / "stat").read_text()
            name = stat[stat.index("(") + 1:stat.rindex(")")]
            fields = stat[stat.rindex(")") + 2:].split()
            ticks = int(fields[11]) + int(fields[12])
            rss = int(fields[21]) * PAGE
            if rss <= 0:
                continue
            snap[int(entry.name)] = (name, ticks,
                                     proc_pss(entry, rss))
        except (OSError, ValueError, IndexError):
            continue
    return snap


def gpu_per_proc():
    """{nome: sm_pct} via nvidia-smi pmon; '-' vira ausência de leitura."""
    out = {}
    try:
        res = subprocess.run(["nvidia-smi", "pmon", "-c", "1"],
                             capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.TimeoutExpired):
        return out
    for line in res.stdout.splitlines():
        parts = line.split()
        # gpu pid type sm mem enc dec jpg ofa command...
        if len(parts) < 10 or not parts[0].isdigit():
            continue
        name = " ".join(parts[9:])
        sm = parts[3]
        if sm == "-":
            continue
        try:
            val = float(sm)
        except ValueError:
            continue
        out[name] = max(out.get(name, 0.0), val)
    return out


def boot_epoch():
    for line in Path("/proc/stat").read_text().splitlines():
        if line.startswith("btime "):
            return int(line.split()[1])
    return None


def vigia_events(since_epoch):
    """Alertas do Hórus do log do vigia desde o início."""
    alerts = []
    for path in (VIGIA_LOG, VIGIA_LOG.with_suffix(".log.1")):
        try:
            lines = path.read_text(errors="ignore").splitlines()
        except OSError:
            continue
        for line in lines:
            # 2026-12-26 12:00:00 ALERTA tipo: título — detalhe
            if " ALERTA " not in line:
                continue
            stamp, rest = line.split(" ALERTA ", 1)
            try:
                when = time.mktime(time.strptime(stamp, "%Y-%m-%d %H:%M:%S"))
            except ValueError:
                continue
            if when < since_epoch:
                continue
            tipo = rest.split(":", 1)[0].strip()
            detail = rest.split("—", 1)[-1].strip() if "—" in rest else rest
            if tipo != "steam-download":
                alerts.append(f"{stamp[11:16]} {detail}")
    return sorted(set(alerts))


# ---------- sessão ----------

class Session:
    def __init__(self):
        self.start = time.time()
        self.boot = boot_epoch() or self.start
        self.cpu_t = []      # (soma, n, pico)
        self.gpu_t = []
        self.ram = []
        self.ram_total = 0.0
        self.disk_peak = None
        self.procs = {}      # nome -> dict de acumulados
        self.prev_snap = None
        self.prev_snap_time = None

    @staticmethod
    def _add(bucket, value):
        if value is None:
            return
        if bucket:
            bucket[0] += value
            bucket[1] += 1
            bucket[2] = max(bucket[2], value)
        else:
            bucket.extend([value, 1, value])

    def sample_fast(self):
        self._add(self.cpu_t, cpu_temp())
        self._add(self.gpu_t, gpu_temp())
        used, total = ram_used_gib()
        self.ram_total = total
        self._add(self.ram, used)
        disk = fullest_disk()
        if disk and (self.disk_peak is None
                     or disk[1] > self.disk_peak[1]):
            self.disk_peak = disk

    def sample_procs(self):
        now = time.time()
        snap = proc_snapshot()
        gpu = gpu_per_proc()
        # RAM agregada por nome (pico)
        rss_by_name = {}
        for pid, (name, ticks, rss) in snap.items():
            if pid == os.getpid():
                continue
            rss_by_name[name] = rss_by_name.get(name, 0) + rss
        for name, rss in rss_by_name.items():
            p = self.procs.setdefault(name, self._new_proc())
            p["rss_peak"] = max(p["rss_peak"], rss)
        # CPU acumulada por nome
        if self.prev_snap is not None:
            for pid, (name, ticks, rss) in snap.items():
                if pid == os.getpid():
                    continue
                prev = self.prev_snap.get(pid)
                if prev and prev[0] == name and ticks >= prev[1]:
                    p = self.procs.setdefault(name, self._new_proc())
                    p["cpu_secs"] += (ticks - prev[1]) / CLK_TCK
        self.prev_snap, self.prev_snap_time = snap, now
        # GPU por nome (média das amostras em que apareceu + pico)
        for name, sm in gpu.items():
            p = self.procs.setdefault(name, self._new_proc())
            p["gpu_sum"] += sm
            p["gpu_n"] += 1
            p["gpu_peak"] = max(p["gpu_peak"], sm)

    @staticmethod
    def _new_proc():
        return {"cpu_secs": 0.0, "rss_peak": 0, "gpu_sum": 0.0,
                "gpu_n": 0, "gpu_peak": 0.0}

    def to_dict(self, end):
        return {
            "start": self.start, "boot": self.boot, "end": end,
            "cpu_t": self.cpu_t, "gpu_t": self.gpu_t, "ram": self.ram,
            "ram_total": self.ram_total, "disk_peak": self.disk_peak,
            "procs": self.procs,
        }

    def save(self):
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        tmp = SESSION_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.to_dict(time.time())))
        tmp.replace(SESSION_FILE)


# ---------- formatação do relatório ----------

def fmt_duration(secs):
    secs = int(secs)
    h, m = secs // 3600, (secs % 3600) // 60
    if h:
        return f"{h}h{m:02d}" if m else f"{h}h"
    return f"{m} min"


def fmt_ram(gib):
    if gib >= 1:
        return f"{gib:.1f}".replace(".", ",") + " GiB"
    return f"{gib * 1024:.0f} MiB"


def avg_peak(bucket):
    if not bucket:
        return None, None
    return bucket[0] / bucket[1], bucket[2]


def render(data, teste=False):
    start, boot, end = data["start"], data["boot"], data["end"]
    duration = end - boot
    collect_secs = max(end - start, 1)
    lt = time.localtime(end)
    data_str = (f"{DIAS[lt.tm_wday].capitalize()}, "
                f"{lt.tm_mday:02d}/{lt.tm_mon:02d}/{lt.tm_year}")
    hora_ini = time.strftime("%H:%M", time.localtime(boot))
    hora_fim = time.strftime("%H:%M", lt)
    cpu_avg, cpu_peak = avg_peak(data["cpu_t"])
    gpu_avg, gpu_peak = avg_peak(data["gpu_t"])
    ram_avg, ram_peak = avg_peak(data["ram"])
    alerts = vigia_events(start)
    disk = data.get("disk_peak")

    def temp_str(avg, peak):
        if avg is None:
            return "sem leitura"
        return f"pico {peak:.0f}°C · média {avg:.0f}°C"

    titulo = "**Resumo da sessão do PC** 🖥️"
    if teste:
        titulo += " (teste — o PC não foi desligado)"
    cabeca = (f"{titulo}\n📅 {data_str} · ligado por "
              f"{fmt_duration(duration)} ({hora_ini} → {hora_fim})")
    if start - boot > 600:
        cabeca += (f"\n_(coleta de estatísticas desde "
                   f"{time.strftime('%H:%M', time.localtime(start))})_")

    quente = (cpu_peak or 0) > 85 or (gpu_peak or 0) > 83
    curto = duration < 3600 and not alerts and not quente and not teste
    if curto:
        return (f"{cabeca}\n"
                f"CPU {temp_str(cpu_avg, cpu_peak)} · "
                f"GPU {temp_str(gpu_avg, gpu_peak)} · "
                f"RAM pico {fmt_ram(ram_peak or 0)}, "
                f"média {fmt_ram(ram_avg or 0)} · "
                f"nenhum alerta. Tudo normal.\n")

    lines = [cabeca, ""]
    lines.append(f"- **CPU:** {temp_str(cpu_avg, cpu_peak)}")
    lines.append(f"- **GPU:** {temp_str(gpu_avg, gpu_peak)}")
    lines.append(f"- **RAM:** pico {fmt_ram(ram_peak or 0)} · "
                 f"média {fmt_ram(ram_avg or 0)} "
                 f"(de {data['ram_total']:.0f} GiB)")
    if disk:
        lines.append(f"- **Disco mais cheio:** {disk[0]} "
                     f"{disk[1]:.0f}% ({disk[2]:.0f} GB livres)")
    lines.append("- **Alertas do Hórus:** " +
                 ("; ".join(alerts) if alerts else "nenhum"))

    top = sorted(data["procs"].items(),
                 key=lambda kv: kv[1]["cpu_secs"], reverse=True)[:5]
    top = [(n, p) for n, p in top if p["cpu_secs"] > 1]
    if top:
        lines += ["", "**Top 5 de quem mais pesou** "
                      "(CPU média da sessão; 100% = um núcleo)"]
        for i, (name, p) in enumerate(top, 1):
            cpu_pct = 100.0 * p["cpu_secs"] / collect_secs
            if p["gpu_n"]:
                gpu_str = f"{p['gpu_sum'] / p['gpu_n']:.0f}%"
            else:
                gpu_str = "—"
            lines.append(
                f"{i}. {name} — CPU {cpu_pct:.0f}% · "
                f"RAM {fmt_ram(p['rss_peak'] / 1073741824)} · "
                f"GPU {gpu_str}")

    if alerts:
        veredito = "teve alerta do Hórus — vale olhar o detalhe acima."
    elif quente:
        veredito = "temperaturas encostaram no limite, mas sem alerta sustentado."
    elif disk and disk[1] > 90:
        veredito = "sessão tranquila, mas o disco mais cheio passou de 90%."
    else:
        veredito = "sessão tranquila, temperaturas folgadas, nada pra se preocupar."
    lines += ["", f"Veredito: {veredito}"]
    return "\n".join(lines) + "\n"


def write_report(data, teste=False):
    end = data["end"]
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(end))
    prefix = "relatorio-teste" if teste else "relatorio"
    name = f"{prefix}-{stamp}.md"
    text = render(data, teste=teste)
    folders = (HISTORY_DIR, SHARED_DIR) if teste else \
        (HISTORY_DIR, PENDING_DIR, SHARED_DIR)
    for folder in folders:
        try:
            folder.mkdir(parents=True, exist_ok=True)
            tmp = folder / (name + ".tmp")
            tmp.write_text(text)
            tmp.replace(folder / name)
        except OSError as e:
            log(f"falha ao gravar em {folder}: {e}")
    # poda do histórico local
    try:
        old = sorted(HISTORY_DIR.glob("relatorio-*.md"))
        for f in old[:-HISTORY_KEEP]:
            f.unlink()
    except OSError:
        pass
    log(f"relatório gravado: {name} (teste={teste})")
    return name


def deliver_pending():
    """Copia relatórios pendentes p/ a pasta compartilhada (próximo
    ligamento, caso a sincronização não tenha dado tempo)."""
    try:
        pending = sorted(PENDING_DIR.glob("relatorio-*.md"))
    except OSError:
        return
    for f in pending:
        try:
            SHARED_DIR.mkdir(parents=True, exist_ok=True)
            dest = SHARED_DIR / f.name
            if not dest.exists():
                tmp = SHARED_DIR / (f.name + ".tmp")
                tmp.write_text(f.read_text())
                tmp.replace(dest)
                log(f"pendente entregue na inicialização: {f.name}")
            f.unlink()
        except OSError as e:
            log(f"falha ao entregar pendente {f.name}: {e}")


# ---------- modos ----------

def run_daemon():
    deliver_pending()
    session = Session()
    session.sample_fast()
    session.sample_procs()
    session.save()
    log("coletor iniciado")

    stopping = {"flag": False}

    def on_term(signum, frame):
        stopping["flag"] = True

    signal.signal(signal.SIGTERM, on_term)
    signal.signal(signal.SIGINT, on_term)

    next_fast = time.time() + SAMPLE_SECS
    next_proc = time.time() + PROC_SECS
    while not stopping["flag"]:
        time.sleep(1)
        now = time.time()
        if now >= next_fast:
            next_fast = now + SAMPLE_SECS
            session.sample_fast()
            session.save()
        if now >= next_proc:
            next_proc = now + PROC_SECS
            session.sample_procs()
            session.save()

    if SUPPRESS_FILE.exists():
        SUPPRESS_FILE.unlink()
        log("encerramento sem relatório (flag de supressão)")
        return
    data = session.to_dict(time.time())
    write_report(data)
    try:
        SESSION_FILE.unlink()
    except OSError:
        pass


def run_teste():
    """Gera relatório de teste a partir da sessão em andamento, sem
    encerrar o coletor nem desligar o PC."""
    try:
        data = json.loads(SESSION_FILE.read_text())
    except (OSError, ValueError):
        print("sem sessão em andamento (coletor parado?)")
        return 1
    data["end"] = time.time()
    name = write_report(data, teste=True)
    print(name)
    return 0


if __name__ == "__main__":
    if "--teste" in sys.argv:
        sys.exit(run_teste())
    run_daemon()
