"""Opaque byte relay for SDK stdio. This module does not parse MCP messages."""

import asyncio
import os
import stat
import sys


async def ready(fd, writing=False):
    loop = asyncio.get_running_loop()
    future = loop.create_future()
    register = loop.add_writer if writing else loop.add_reader
    remove = loop.remove_writer if writing else loop.remove_reader
    register(fd, lambda: None if future.done() else future.set_result(None))
    try:
        # kqueue can omit a named FIFO's final EOF/EPIPE readiness transition.
        # Keep event-driven I/O, but periodically retry the nonblocking syscall
        # so an exited upstream cannot turn into a protocol initialization wait.
        try:
            await asyncio.wait_for(future, timeout=0.05)
        except TimeoutError:
            pass
    finally:
        remove(fd)


async def copy_bytes(source, destination):
    while True:
        try:
            data = os.read(source, 65536)
        except BlockingIOError:
            await ready(source)
            continue
        if not data:
            return
        pending = memoryview(data)
        while pending:
            try:
                pending = pending[os.write(destination, pending):]
            except BlockingIOError:
                await ready(destination, writing=True)


def open_directory(root, relative, device, inode):
    descriptor = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for component in relative.split("/"):
            if component in {"", ".", ".."}:
                raise ValueError()
            child = os.open(component, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = child
        info = os.fstat(descriptor)
        if (info.st_dev, info.st_ino) != (device, inode):
            raise ValueError()
        return descriptor
    except BaseException:
        os.close(descriptor)
        raise


def open_fifo(directory, name, mode, device, inode):
    descriptor = os.open(name, mode | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=directory)
    info = os.fstat(descriptor)
    if not stat.S_ISFIFO(info.st_mode) or info.st_nlink != 1 or (info.st_dev, info.st_ino) != (device, inode):
        os.close(descriptor)
        raise ValueError()
    return descriptor


async def main():
    root, relative, *identities = sys.argv[1:]
    directory_dev, directory_ino, input_dev, input_ino, output_dev, output_ino = map(int, identities)
    directory = open_directory(root, relative, directory_dev, directory_ino)
    descriptors = []
    tasks = []
    try:
        into_hub = open_fifo(directory, "stdin.fifo", os.O_WRONLY, input_dev, input_ino)
        descriptors.append(into_hub)
        from_hub = open_fifo(directory, "stdout.fifo", os.O_RDONLY, output_dev, output_ino)
        descriptors.append(from_hub)
        os.set_blocking(0, False)
        os.set_blocking(1, False)
        tasks = [asyncio.create_task(copy_bytes(0, into_hub)),
                 asyncio.create_task(copy_bytes(from_hub, 1))]
        done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in pending:
            task.cancel()
        for task in done:
            task.result()
    finally:
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        for descriptor in descriptors:
            os.close(descriptor)
        os.close(directory)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except Exception:
        # The SDK owns failure reporting; do not render paths or upstream text.
        sys.exit(1)
