"""Namespace rules of an SVG, checked without ever copying a URI into a name.

Usage: ``scope.enter(name, pairs)`` at every start tag and ``scope.leave()`` at its
end. Expat would write the whole URI in front of every element and attribute name.
"""
from __future__ import annotations

from relief_anything.units import MEGABYTE  # bytes per megabyte

MAX_URI_CHARS = 256  # real namespace URIs have about 50
# What a tree with "{uri}name" names would copy: the URI length of every name.
MAX_EXPANDED_CHARS = 16 * MEGABYTE
XML_URI = "http://www.w3.org/XML/1998/namespace"  # always bound to "xml"
XMLNS_URI = "http://www.w3.org/2000/xmlns/"  # may not be bound at all


class NamespaceError(ValueError):
    """Names that break the namespace rules; a tree parser would refuse them."""


class ExpandedNamesError(Exception):
    """Too many long URIs in front of too many names."""


def split_name(name: str) -> tuple[str, str]:
    """Separate prefix and local name.

    Args:
        name: Element or attribute name as written.

    Returns:
        (prefix, local name); the prefix is "" without a colon.

    Raises:
        NamespaceError: The colons make no qualified name.
    """
    prefix, colon, local = name.partition(":")
    if not colon:
        return "", name
    # One colon, something on both sides and a name start after it.
    if not prefix or not local or ":" in local or local[0] in "-.0123456789":
        raise NamespaceError(name)
    return prefix, local


def declared_prefix(name: str) -> str | None:
    """Tell namespace declarations from other attributes.

    Args:
        name: Attribute name as written.

    Returns:
        The declared prefix, "" for the default namespace, else None.
    """
    if name == "xmlns":
        return ""
    # Every other attribute is an ordinary one.
    if not name.startswith("xmlns:"):
        return None
    return split_name(name)[1]


class NamespaceScope:
    """The prefixes in force while a document is read."""

    def __init__(self) -> None:
        """Start with the one prefix XML predeclares. Args: none. Returns: none."""
        self.bound: dict[str, list[str]] = {"xml": [XML_URI]}  # prefix -> URI stack
        self.declared: list[list[str]] = []  # prefixes of each open element
        self.expanded = 0  # URI characters all names stand for

    def enter(self, name: str, names: list[str], values: list[str]) -> None:
        """Apply the declarations of one element and check all its names.

        Args:
            name: Element name as written.
            names: Attribute names as written.
            values: Their values, in the same order.

        Returns:
            Nothing.

        Raises:
            NamespaceError: Broken rule or unknown prefix.
            ExpandedNamesError: The names stand for too much URI text.
        """
        # Declarations count for the element that carries them.
        self.declared.append([])
        for attribute, value in zip(names, values, strict=True):
            prefix = declared_prefix(attribute)
            # All declarations first: they may stand after their use.
            if prefix is not None:
                self._declare(prefix, value)
        prefix = split_name(name)[0]
        # Only the default namespace may be missing altogether.
        self._count(self._uri(prefix) if prefix else self._default_uri())
        self._check_attributes(names)

    def leave(self) -> None:
        """Forget the declarations of the element that ends. Returns: nothing."""
        for prefix in self.declared.pop():
            self.bound[prefix].pop()

    def _declare(self, prefix: str, uri: str) -> None:
        """Bind a prefix within the reserved names and length rules.

        Args:
            prefix: "" for the default namespace.
            uri: Namespace URI, "" undeclares the default.

        Returns:
            Nothing.
        """
        # "}" separates URI and name in the engine's tree.
        if len(uri) > MAX_URI_CHARS or "}" in uri or prefix == "xmlns":
            raise NamespaceError(prefix)
        # "xml" and its URI belong together; the xmlns URI is never bound.
        if (prefix == "xml") != (uri == XML_URI) or uri == XMLNS_URI:
            raise NamespaceError(prefix)
        # Only the default namespace can be undeclared.
        if prefix and not uri:
            raise NamespaceError(prefix)
        self.bound.setdefault(prefix, []).append(uri)
        self.declared[-1].append(prefix)

    def _uri(self, prefix: str) -> str:
        """Look a prefix up. Args: prefix. Returns: URI, else NamespaceError."""
        stack = self.bound.get(prefix)
        # Never declared, or the declaring element has ended.
        if not stack:
            raise NamespaceError(prefix)
        return stack[-1]

    def _default_uri(self) -> str:
        """URI of unprefixed elements. Args: none. Returns: URI or ""."""
        stack = self.bound.get("")
        return stack[-1] if stack else ""

    def _count(self, uri: str) -> None:
        """Add one use of a URI to the total. Args: uri. Returns: nothing."""
        self.expanded += len(uri)
        if self.expanded > MAX_EXPANDED_CHARS:
            raise ExpandedNamesError

    def _check_attributes(self, names: list[str]) -> None:
        """Every prefix must be known and no expanded name may repeat.

        Args:
            names: Attribute names as written.

        Returns:
            Nothing.
        """
        used: dict[str, str] = {}  # prefix -> URI among these attributes
        prefixed = []  # (prefix, local name) of the names with a colon
        for attribute in names:
            # Unprefixed attributes have no namespace; declarations are done.
            if ":" not in attribute or declared_prefix(attribute) is not None:
                continue
            prefix, local = split_name(attribute)
            # An unknown prefix fails here.
            used[prefix] = self._uri(prefix)
            self._count(used[prefix])
            prefixed.append((prefix, local))
        # Only two prefixes of one URI can name the same attribute twice.
        if len(set(used.values())) == len(used):
            return
        expanded = {(used[prefix], local) for prefix, local in prefixed}
        # Fewer pairs than names means two names are one.
        if len(expanded) < len(prefixed):
            raise NamespaceError("duplicate attribute")
