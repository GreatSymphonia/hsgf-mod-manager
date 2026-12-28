"""Build a patched copy of the Hot Shots Golf Fore! (USA) ISO.

The game finds its files through the disc file table in ZZBIN/SYSTEM.BIN (32-byte entries
at VA 0x2F9900: name pointer, start LBA, end LBA, sector count; see
docs/analysis/pcsx2-round-start-crash.md). Replaced files are appended after the end of
the original image; the table entry and the ISO9660 directory record of each one are
pointed at the new data, and the volume size in the primary volume descriptor is updated.
Byte patches to SYSTEM.BIN (for example the golfers' colour counts) are applied too.

The original ISO is only read. The output is created by copying it once; later runs
restore every changed sector from the original before patching again, so they are cheap.

usage (as a module): build(orig_iso, out_iso, files={'\\\\PC\\\\PC23\\\\PC2301.XB': bytes},
                           system_patches={va: bytes})
"""
import os, shutil, struct

SECTOR = 2048
SYS_BASE = 0x22CC80          # SYSTEM.BIN load address (MWo3 header base)
TABLE_VA = 0x2F9900
TABLE_COUNT = 6174


def _read(f, lba, n=1):
    f.seek(lba * SECTOR)
    return f.read(n * SECTOR)


def iso_records(f):
    """yield (path, record_sector_lba, offset_in_sector, extent, size, is_dir) for every entry"""
    pvd = _read(f, 16)
    assert pvd[1:6] == b'CD001'
    root = pvd[156:156 + 34]
    stack = [('', struct.unpack_from('<I', root, 2)[0], struct.unpack_from('<I', root, 10)[0])]
    while stack:
        path, lba, size = stack.pop()
        data = _read(f, lba, (size + SECTOR - 1) // SECTOR)
        pos = 0
        while pos < size:
            ln = data[pos]
            if ln == 0:
                pos = (pos // SECTOR + 1) * SECTOR
                continue
            ext = struct.unpack_from('<I', data, pos + 2)[0]
            sz = struct.unpack_from('<I', data, pos + 10)[0]
            flags = data[pos + 25]
            nl = data[pos + 32]
            name = data[pos + 33:pos + 33 + nl]
            if name not in (b'\0', b'\1'):
                nm = name.decode('ascii')
                full = path + '\\' + nm
                yield full, lba + pos // SECTOR, pos % SECTOR, ext, sz, bool(flags & 2)
                if flags & 2:
                    stack.append((full, ext, sz))
            pos += ln


def sysbin_lba(f):
    for path, _, _, ext, sz, d in iso_records(f):
        if path.upper() == '\\ZZBIN\\SYSTEM.BIN;1':
            return ext, sz
    raise KeyError('SYSTEM.BIN')


def build(orig_iso, out_iso, files, system_patches=None):
    orig_size = os.path.getsize(orig_iso)
    assert orig_size % SECTOR == 0
    if not os.path.exists(out_iso) or os.path.getsize(out_iso) < orig_size:
        tmp = out_iso + '.part'
        shutil.copyfile(orig_iso, tmp)
        os.replace(tmp, out_iso)
    with open(orig_iso, 'rb') as fo, open(out_iso, 'r+b') as fw:
        fw.truncate(orig_size)
        recs = {p.upper(): (rl, ro, ext, sz) for p, rl, ro, ext, sz, d in iso_records(fo)}
        sys_lba, sys_size = sysbin_lba(fo)
        nsec_sys = (sys_size + SECTOR - 1) // SECTOR
        # restore every sector this tool may have changed in an earlier run
        touched = {16} | {rl for rl, _, _, _ in recs.values()}
        for lba in sorted(touched):
            fw.seek(lba * SECTOR); fw.write(_read(fo, lba))
        sysbin = bytearray(_read(fo, sys_lba, nsec_sys)[:sys_size])
        for va, data in (system_patches or {}).items():
            o = va - SYS_BASE
            sysbin[o:o + len(data)] = data
        # file table: name -> entry offset
        tab = {}
        for i in range(TABLE_COUNT):
            o = TABLE_VA - SYS_BASE + 32 * i
            nptr = struct.unpack_from('<I', sysbin, o)[0] - SYS_BASE
            name = bytes(sysbin[nptr:sysbin.index(b'\0', nptr)]).decode('ascii')
            tab[name.upper()] = o
        end_lba = orig_size // SECTOR
        fw.seek(end_lba * SECTOR)
        dir_patches = {}
        for name, data in files.items():
            key = name.upper() + (';1' if not name.endswith(';1') else '')
            if key not in tab or key not in recs:
                raise KeyError(name)
            nsec = (len(data) + SECTOR - 1) // SECTOR
            fw.write(data + bytes(nsec * SECTOR - len(data)))
            o = tab[key]
            struct.pack_into('<IIIIII', sysbin, o + 8, end_lba, 0, end_lba + nsec - 1, 0, nsec, 0)
            rl, ro, _, _ = recs[key]
            dir_patches.setdefault(rl, []).append((ro, end_lba, len(data)))
            end_lba += nsec
        # SYSTEM.BIN in place (same size)
        fw.seek(sys_lba * SECTOR); fw.write(bytes(sysbin))
        # ISO9660 directory records
        for rl, items in dir_patches.items():
            sec = bytearray(_read(fo, rl))
            for ro, lba, size in items:
                struct.pack_into('<I', sec, ro + 2, lba); struct.pack_into('>I', sec, ro + 6, lba)
                struct.pack_into('<I', sec, ro + 10, size); struct.pack_into('>I', sec, ro + 14, size)
            fw.seek(rl * SECTOR); fw.write(bytes(sec))
        # volume space size
        pvd = bytearray(_read(fo, 16))
        struct.pack_into('<I', pvd, 80, end_lba); struct.pack_into('>I', pvd, 84, end_lba)
        fw.seek(16 * SECTOR); fw.write(bytes(pvd))
        fw.truncate(end_lba * SECTOR)
    return end_lba
