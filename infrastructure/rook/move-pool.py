#!/usr/bin/env python3
"""Rewrites the files of a CephFS folder into the folder's current data pool.

A folder's layout only applies to new files. Each file is copied, checked,
then swapped in atomically under all its names, so hard links survive and only
one file at a time takes double the space. Safe to stop and run again: files
already in the pool are skipped.

  move-pool.py /pvc-xxx rpcu-fs-single [--dry-run]
"""
import hashlib
import os
import stat
import sys
import time

import cephfs

CHUNK = 16 * 1024 * 1024
TMP = ".move-pool.tmp"
QUIET = 3600  # leaves files changed in the last hour alone: may be in use


def main():
    root, pool = sys.argv[1].rstrip("/"), sys.argv[2]
    dry = "--dry-run" in sys.argv
    fs = cephfs.LibCephFS(conffile="/etc/ceph/ceph.conf")
    # The toolbox is not root: without this it may not write.
    fs.conf_set("client_permissions", "false")
    fs.mount(filesystem_name=b"rpcu-fs")
    if fs.getxattr(root, "ceph.dir.layout.pool").decode() != pool:
        sys.exit(f"{root} does not use {pool}")

    files = {}  # inode -> its names

    def walk(folder):
        d = fs.opendir(folder)
        names = []
        while (e := fs.readdir(d)) is not None:
            names.append((e.d_name.decode("utf-8", "surrogateescape"), e.is_dir()))
        fs.closedir(d)
        for name, is_dir in names:
            path = f"{folder}/{name}"
            if name in (".", "..", TMP):
                continue
            if is_dir:
                walk(path)
                continue
            st = fs.lstat(enc(path))
            if stat.S_ISREG(st.st_mode):
                files.setdefault(st.st_ino, []).append(path)

    walk(root)
    done = moved = skipped = failed = 0
    for paths in files.values():
        path = enc(paths[0])
        if fs.getxattr(path, "ceph.file.layout.pool").decode() == pool:
            done += 1
            continue
        st = fs.stat(path)
        if st.st_nlink != len(paths):
            print(f"skip, {st.st_nlink} links but {len(paths)} found: {paths[0]}", flush=True)
            skipped += 1
            continue
        if time.time() - max(st.st_mtime.timestamp(), 0) < QUIET:
            print(f"skip, changed recently: {paths[0]}", flush=True)
            skipped += 1
            continue
        if dry:
            moved += st.st_size
            continue
        if copy(fs, root, paths, path, st, pool):
            moved += st.st_size
            print(f"{moved / 1e9:.1f} GB moved: {paths[0]}", flush=True)
        else:
            failed += 1
    print(f"{'would move' if dry else 'moved'} {moved / 1e9:.1f} GB, already there {done} files, skipped {skipped}, failed {failed}")
    fs.unmount()
    sys.exit(1 if failed else 0)


def enc(path):
    return path.encode("utf-8", "surrogateescape")


def digest(fs, path):
    h, off, fd = hashlib.blake2b(), 0, fs.open(path, os.O_RDONLY)
    while data := fs.read(fd, off, CHUNK):
        h.update(data)
        off += len(data)
    fs.close(fd)
    return h.digest()


def copy(fs, root, paths, path, st, pool):
    tmp = enc(f"{root}/{TMP}")
    try:
        fs.unlink(tmp)
    except cephfs.ObjectNotFound:
        pass
    h, off = hashlib.blake2b(), 0
    src, dst = fs.open(path, os.O_RDONLY), fs.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    while data := fs.read(src, off, CHUNK):
        h.update(data)
        written = 0
        while written < len(data):
            written += fs.write(dst, data[written:], off + written)
        off += len(data)
    fs.fsync(dst, 0)
    fs.close(src)
    fs.close(dst)
    fs.chown(tmp, st.st_uid, st.st_gid)
    fs.chmod(tmp, stat.S_IMODE(st.st_mode))
    fs.utimes(tmp, (st.st_atime.timestamp(), st.st_mtime.timestamp()))
    now = fs.stat(path)
    if (
        off != st.st_size
        or (now.st_size, now.st_mtime, now.st_nlink) != (st.st_size, st.st_mtime, st.st_nlink)
        or fs.getxattr(tmp, "ceph.file.layout.pool").decode() != pool
        or digest(fs, tmp) != h.digest()
    ):
        fs.unlink(tmp)
        print(f"FAILED, left as it was: {paths[0]}", flush=True)
        return False
    # The last name takes the file itself, the others a link to it.
    for name in paths[1:]:
        link = enc(f"{root}/{TMP}.link")
        fs.link(tmp, link)
        fs.rename(link, enc(name))
    fs.rename(tmp, path)
    return True


if __name__ == "__main__":
    main()
