"""Lint the documents of a corpus while the import reads them, and report both afterward."""

import logging
import traceback

from aaspect.app.import_blocks import import_blocks
from aaspect.app.import_corpus import ImportResult
from aaspect.domain.blocks import Finding, Location, Severity
from aaspect.domain.id_collisions import Environment
from aaspect.domain.lint.linter import Linter
from aaspect.domain.lint.section import lint_blocks
from aaspect.domain.report import Section, SectionStatus
from aaspect.domain.templates.catalogue import Catalogue

SECTION_KEY = "lint"
SECTION_TITLE = "Lint"

logger = logging.getLogger(__name__)


class CorpusLint:
    """Fed every environment the import reads. A failure of the linter on one document is
    noted and the next one linted: the import must not count a document as unreadable
    because the linter tripped over it, nor lose the lint of the others."""

    def __init__(self) -> None:
        self._linter = Linter()
        self._failed: list[str] = []
        self._observed: set[str] = set()

    def observe(self, label: str, environment: Environment) -> None:
        self._observed.add(label)
        try:
            self._linter.add(label, environment)
        except Exception as error:  # Noted for the report; the next document is linted.
            self._failed.append(label)
            # Only the type and the stack: the message can quote values from the file.
            # The error is not kept, since its frames hold the whole environment.
            stack = "".join(traceback.format_tb(error.__traceback__))
            logger.error("Lint failed on a document: %s\n%s", type(error).__name__, stack)

    def section(self, catalogue: Catalogue | Exception | None, imported: ImportResult) -> Section:
        """The import's blocks, then the lint's. `catalogue`: the templates the corpus was
        checked against, an exception if they could not be loaded, None without templates."""
        template_ids = catalogue.submodel_ids if isinstance(catalogue, Catalogue) else None
        linted = lint_blocks(self._linter.finish(template_ids))
        blocks = (*import_blocks(imported), *linted, *self._gaps(imported))
        # The import names each document it could not import; a lint error lists each
        # problem once with the first of its files, so not every file it affects.
        names_every_file = not any(
            isinstance(block, Finding) and block.severity is Severity.ERROR for block in linted
        )
        return Section(
            SECTION_KEY,
            SECTION_TITLE,
            SectionStatus.COMPLETED,
            blocks,
            names_every_file=names_every_file,
        )

    def _gaps(self, imported: ImportResult) -> list[Finding]:
        """The documents the lint did not cover."""
        gaps: list[Finding] = []
        if self._failed:
            gaps.append(
                Finding(
                    "lint-failed",
                    Severity.WARNING,
                    f"Linted only in part: the linter failed on {len(self._failed):,} files."
                    " The server log has the details.",
                    tuple(Location(file=label) for label in self._failed[:1_000]),
                )
            )
        unlinted = [
            failure.source
            for failure in imported.not_imported
            if failure.source not in self._observed
        ]
        if unlinted:
            files, them, their = (
                ("1 file", "it", "its")
                if len(unlinted) == 1
                else (f"{len(unlinted):,} files", "them", "their")
            )
            gaps.append(
                Finding(
                    "lint-coverage",
                    Severity.INFO,
                    f"{files} not linted: the import could not read {them}, or refused {them}"
                    f" for {their} size or the time limit.",
                    tuple(Location(file=label) for label in unlinted[:1_000]),
                )
            )
        return gaps
