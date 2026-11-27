from __future__ import annotations

import re


_CHEMICAL_TOKEN = re.compile(r"\b[A-Za-z][A-Za-z0-9().]*\b")
_SUBSCRIPT_STOICHIOMETRY = re.compile(r"(?<=[A-Za-z)])(\d+(?:\.\d+)?)")
_ELEMENTS = {
    "H", "He", "Li", "Be", "B", "C", "N", "O", "F", "Ne",
    "Na", "Mg", "Al", "Si", "P", "S", "Cl", "Ar",
    "K", "Ca", "Sc", "Ti", "V", "Cr", "Mn", "Fe", "Co", "Ni", "Cu", "Zn",
    "Ga", "Ge", "As", "Se", "Br", "Kr",
    "Rb", "Sr", "Y", "Zr", "Nb", "Mo", "Tc", "Ru", "Rh", "Pd", "Ag", "Cd",
    "In", "Sn", "Sb", "Te", "I", "Xe",
    "Cs", "Ba", "La", "Ce", "Pr", "Nd", "Pm", "Sm", "Eu", "Gd", "Tb", "Dy",
    "Ho", "Er", "Tm", "Yb", "Lu", "Hf", "Ta", "W", "Re", "Os", "Ir", "Pt",
    "Au", "Hg", "Tl", "Pb", "Bi", "Po", "At", "Rn",
}


def origin_chemical_subscripts(text: object) -> str:
    """Return Origin rich text where chemical-formula digits are subscripts."""
    value = "" if text is None else str(text)

    def replace_token(match: re.Match[str]) -> str:
        token = match.group(0)
        if "\\-(" in token or not any(ch.isdigit() for ch in token):
            return token
        if not _looks_like_formula_token(token):
            return token
        return _SUBSCRIPT_STOICHIOMETRY.sub(r"\\-(\1)", token)

    return _CHEMICAL_TOKEN.sub(replace_token, value)


def origin_bold_text(text: object) -> str:
    value = origin_chemical_subscripts(text)
    if not value.strip() or "\\b(" in value:
        return value
    return f"\\b({value})"


# Single-element tokens are subscripted only for real molecules; otherwise
# a token such as "B3" or "S1" is a sample code, not boron-3 or sulfur-1.
_SINGLE_ELEMENT_MOLECULES = {"H2", "N2", "O2", "O3", "F2", "Cl2", "Br2", "I2", "S8", "P4", "C60", "C70"}


def _looks_like_formula_token(token: str) -> bool:
    if token.casefold() in {"xrd", "epr", "xps", "pl", "ftir", "raman"}:
        return False
    stripped = re.sub(r"[\d.]+", "", token)
    if not any(ch.isupper() for ch in stripped):
        return False
    element_count = _formula_element_count(stripped.replace("(", "").replace(")", ""))
    if element_count is None:
        return False
    return element_count > 1 or token in _SINGLE_ELEMENT_MOLECULES


def _can_parse_formula_letters(value: str) -> bool:
    return _formula_element_count(value) is not None


def _formula_element_count(value: str) -> int | None:
    """Number of element symbols spelling ``value``, or None if it is not a formula."""

    index = 0
    count = 0
    while index < len(value):
        char = value[index]
        if not char.isalpha():
            return None
        if char.islower():
            return None
        two = value[index : index + 2]
        if len(two) == 2:
            candidate = two[0].upper() + two[1].lower()
            if candidate in _ELEMENTS:
                index += 2
                count += 1
                continue
        one = char.upper()
        if one not in _ELEMENTS:
            return None
        index += 1
        count += 1
    return count
