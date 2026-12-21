"""The static files as the site serves them: WhiteNoise's hashed, gzipped copies, with the notes taken out of the site's
own stylesheets on the way. The owner's PageSpeed brief, 21 Dec 2026: site.css reached a browser as 84 KB, gzipped,
before a page could be drawn, and most of it was the comments that explain it. The files in web/static keep every
comment; only the copies collectstatic makes for the browser are lean."""

import os
import re

from whitenoise.storage import CompressedManifestStaticFilesStorage

# A string, kept as it is, or a comment, taken out. Strings are tried first at each place, so a "/*" inside one is
# never read as a comment, and a quote inside a comment never starts a string.
STRING_OR_COMMENT = re.compile(r'"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])*\'|/\*.*?\*/', re.S)
STRING = re.compile(r'"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])*\'', re.S)
NAME = re.compile(r"[\w-]")
SPACES = re.compile(r"\s+")
AROUND = re.compile(r" ?([{};]) ?")


def lean_css(text):
    """``text`` without its comments and with each run of white space as one space, none beside { } or ;. Strings are
    untouched. A comment between two parts of a name leaves a space, as the browser keeps them apart; anywhere else it
    goes without a trace, as it does for the browser (.a/**/.b is .a.b)."""

    def drop(found):
        piece = found.group(0)
        if not piece.startswith("/*"):
            return piece
        before, after = text[found.start() - 1:found.start()], text[found.end():found.end() + 1]
        return " " if before and after and NAME.match(before) and NAME.match(after) else ""

    plain = STRING_OR_COMMENT.sub(drop, text)
    parts, at = [], 0
    for found in STRING.finditer(plain):
        parts.append(AROUND.sub(r"\1", SPACES.sub(" ", plain[at:found.start()])))
        parts.append(found.group(0))
        at = found.end()
    parts.append(AROUND.sub(r"\1", SPACES.sub(" ", plain[at:])))
    return "".join(parts).strip() + "\n"


class LeanStaticFilesStorage(CompressedManifestStaticFilesStorage):
    """WhiteNoise's storage (hashed names, gzip), reading the site's own stylesheets (css/) lean: the copy under its
    plain name is rewritten without the comments, and the hashed copy, its hash and the gzipped copies are made from
    that. Each run starts again from the file in web/static, so running collectstatic twice gives the same files."""

    def post_process(self, paths, dry_run=False, **options):
        if not dry_run:
            paths = dict(paths)
            for name, (storage, path) in list(paths.items()):
                if name.startswith("css/") and name.endswith(".css"):
                    with storage.open(path) as source:
                        lean = lean_css(source.read().decode("utf-8"))
                    target = self.path(name)
                    if os.path.islink(target):   # collectstatic --link: never write through to the file in web/static
                        os.unlink(target)
                    with open(target, "w", encoding="utf-8", newline="\n") as copy:
                        copy.write(lean)
                    paths[name] = (self, name)
        yield from super().post_process(paths, dry_run=dry_run, **options)
