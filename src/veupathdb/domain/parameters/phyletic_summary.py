"""The short reading of a phyletic expression a researcher scans: each unit names
its genomes by the one species, genus or clade that holds exactly them."""

from __future__ import annotations

from collections.abc import Callable, Sequence

from veupathdb.domain.parameters.phyletic import PhyleticTree, species_of
from veupathdb.domain.parameters.phyletic_expression import (
    Combination,
    PhyleticExpression,
    TaxaCount,
    Term,
)

_LISTED = 3
_GROUPED = 2


class _Taxa:
    def __init__(self, tree: PhyleticTree) -> None:
        self.tree = tree
        self.labels: dict[str, str] = {}
        self.species: dict[str, str] = {}
        self.order: dict[str, int] = {}
        for node in tree.nodes():
            if not node.clade:
                self.labels[node.code] = node.label
                self.species[node.code] = species_of(node.label)
                self.order[node.code] = len(self.order)
        self.of_species = self._grouped(lambda genome: self.species[genome])
        self.of_genus = self._grouped(lambda genome: self.species[genome].split()[0])
        self.clades = [
            (node.label, frozenset(tree.genomes_under([node.code])))
            for node in tree.nodes()
            if node.clade
        ]

    def _grouped(self, key: Callable[[str], str]) -> dict[str, frozenset[str]]:
        grouped: dict[str, set[str]] = {}
        for genome in self.order:
            grouped.setdefault(key(genome), set()).add(genome)
        return {name: frozenset(held) for name, held in grouped.items()}

    def genomes(self, codes: Sequence[str]) -> frozenset[str]:
        return frozenset(self.tree.genomes_under(codes))

    def one_species(self, genomes: frozenset[str]) -> str | None:
        names = {self.species[genome] for genome in genomes}
        if len(names) != 1:
            return None
        name = names.pop()
        return name if self.of_species[name] == genomes else None

    def name(self, genomes: frozenset[str]) -> str:
        if len(genomes) == 1:
            return self.labels[next(iter(genomes))]
        species = self.one_species(genomes)
        if species is not None:
            return species
        genus = next((g for g, held in self.of_genus.items() if held == genomes), None)
        if genus is not None:
            return genus
        clade = [label for label, held in self.clades if held == genomes]
        if clade:
            return clade[-1]
        ordered = sorted(genomes, key=self.order.__getitem__)
        return f"these {len(ordered)}: {_listed([self.labels[g] for g in ordered])}"


def _listed(names: Sequence[str]) -> str:
    shown = ", ".join(names[:_LISTED])
    rest = len(names) - _LISTED
    return f"{shown} and {rest} more" if rest > 0 else shown


def _unit(unit: TaxaCount, taxa: _Taxa) -> str:
    genomes = taxa.genomes(unit.codes)
    named = taxa.name(genomes)
    if unit.absence():
        return f"no {unit.unit_word()} of {named}"
    if unit.taxa and unit.op in {">=", "="} and unit.count == len(genomes) > 1:
        return f"all {unit.count} genomes of {named}"
    return f"{unit.bound()} of {named}"


def _each_species(bound: str, species: list[str], taxa: _Taxa) -> str:
    genera = {name.split()[0] for name in species}
    if len(genera) == 1:
        genus = genera.pop()
        in_genus = {taxa.species[g] for g in taxa.of_genus[genus]}
        if in_genus == set(species):
            return f"{bound} in each {genus} species ({len(species)} species)"
    return f"{bound} in each of {len(species)} species: {_listed(species)}"


def _species_unit(term: Term, taxa: _Taxa) -> tuple[str, str] | None:
    match term:
        case TaxaCount() if not term.absence():
            species = taxa.one_species(taxa.genomes(term.codes))
            return None if species is None else (term.bound(), species)
        case _:
            return None


def _all_of(terms: Sequence[Term], taxa: _Taxa) -> list[str]:
    grouped: dict[str, list[str]] = {}
    for term in terms:
        held = _species_unit(term, taxa)
        if held is not None:
            grouped.setdefault(held[0], []).append(held[1])
    parts: list[str] = []
    for term in terms:
        held = _species_unit(term, taxa)
        if held is None or len(grouped[held[0]]) < _GROUPED:
            parts.append(_read(term, taxa, nested=True))
        elif grouped[held[0]][0] == held[1]:
            parts.append(_each_species(held[0], grouped[held[0]], taxa))
    return parts


def _read(term: Term, taxa: _Taxa, *, nested: bool) -> str:
    match term:
        case TaxaCount():
            return _unit(term, taxa)
        case Combination():
            return _combined(term, taxa, nested=nested)


def _combined(term: Combination, taxa: _Taxa, *, nested: bool) -> str:
    if term.join == "AND":
        parts = _all_of(term.terms, taxa)
    else:
        parts = [_read(t, taxa, nested=True) for t in term.terms]
    text = f" {term.join.lower()} ".join(parts)
    return f"({text})" if nested and len(parts) > 1 else text


def summarize_expression(expression: PhyleticExpression, tree: PhyleticTree) -> str:
    """The expression in taxon names: a set of genomes reads as the one genome,
    species, genus or clade that holds exactly it, and units of one bound over
    whole species read as one clause."""
    return _read(expression.root, _Taxa(tree), nested=False)


__all__ = ["summarize_expression"]
