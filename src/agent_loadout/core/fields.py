"""
Field vocabularies, untrusted records, and structural diagnostic addresses.
"""

from dataclasses import dataclass
from dataclasses import field as dataclass_field
from typing import Generic, Self, TypeVar, overload


class RecordNode:
    """
    An expected fixed-key object shape, not a validated input value.
    """

    __slots__ = ()


class ValueNode:
    """
    An expected terminal field shape without a validated value type.
    """

    __slots__ = ()


_Item = TypeVar("_Item")


class MapNode(Generic[_Item]):
    """
    An expected string-keyed map whose members share an address shape.
    """

    __slots__ = ()


class SequenceNode(Generic[_Item]):
    """
    An expected sequence whose items share an address shape.
    """

    __slots__ = ()


class RawJsonNode:
    """
    An unknown JSON shape permitting only raw member and index navigation.
    """

    __slots__ = ()


_Owner = TypeVar("_Owner", bound=RecordNode)
_Shape_co = TypeVar("_Shape_co", covariant=True)


@dataclass(frozen=True, slots=True)
class Field(Generic[_Owner, _Shape_co]):
    """
    One immutable wire name belonging to a specific record vocabulary.
    """

    name: str


@dataclass(frozen=True, slots=True)
class RecordSpec(Generic[_Owner]):
    """
    Ordered required fields and optional fields for an explicit structural check.
    """

    required: tuple[Field[_Owner, object], ...]
    optional: tuple[Field[_Owner, object], ...] = ()
    allowed: frozenset[str] = dataclass_field(init=False)

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "allowed",
            frozenset(field.name for group in (self.required, self.optional) for field in group),
        )


class Record(Generic[_Owner]):
    """
    Access an owned or borrowed dictionary without claiming its values are valid.
    """

    __slots__ = ("_value",)

    def __init__(self, value: dict[str, object] | None = None) -> None:
        self._value: dict[str, object] = {} if value is None else value

    def __getitem__(self, field: Field[_Owner, object]) -> object:
        return self._value[field.name]

    def __setitem__(self, field: Field[_Owner, object], value: object) -> None:
        self._value[field.name] = value

    def has(self, field: Field[_Owner, object]) -> bool:
        return field.name in self._value

    def get(self, field: Field[_Owner, object], default: object = None) -> object:
        return self._value.get(field.name, default)

    @property
    def value(self) -> dict[str, object]:
        """
        Return the backing dictionary without copying it.
        """
        return self._value


_Node = TypeVar("_Node")


@dataclass(frozen=True, slots=True, init=False)
class Address(Generic[_Node]):
    """
    An immutable diagnostic location with shape-restricted indexing.
    """

    __iter__ = None  # An address is not an iterable collection.

    _context: str | None
    _segments: tuple[str | int, ...]

    def __init__(self, *, context: str | None = None) -> None:
        object.__setattr__(self, "_context", context)
        object.__setattr__(self, "_segments", ())

    @overload
    def __getitem__[Owner: RecordNode, Child](
        self: Address[Owner], selector: Field[Owner, Child]
    ) -> Address[Child]: ...

    @overload
    def __getitem__[Item](self: Address[MapNode[Item]], selector: str) -> Address[Item]: ...

    @overload
    def __getitem__[Item](self: Address[SequenceNode[Item]], selector: int) -> Address[Item]: ...

    def __getitem__(self, selector: object) -> object:
        """
        Build a child address from an owned field, map key, or sequence index.
        """
        if isinstance(selector, Field):
            segment = selector.name
        elif isinstance(selector, (str, int)):
            segment = selector
        else:
            raise TypeError("Expected a field, map key or sequence index")

        return Address[object]._from_segments(self._context, (*self._segments, segment))

    def unknown_field[Owner: RecordNode](self: Address[Owner], key: str) -> Address[RawJsonNode]:
        return Address[RawJsonNode]._from_segments(self._context, (*self._segments, key))

    def raw_member(self: Address[RawJsonNode], key: str) -> Address[RawJsonNode]:
        return Address[RawJsonNode]._from_segments(self._context, (*self._segments, key))

    def raw_index(self: Address[RawJsonNode], index: int) -> Address[RawJsonNode]:
        return Address[RawJsonNode]._from_segments(self._context, (*self._segments, index))

    def render(self) -> str:
        """
        Fold segments using the existing diagnostic spelling, including root resets.
        """
        rendered = "$" if self._context is None else self._context
        for segment in self._segments:
            text = str(segment) if isinstance(segment, int) else segment
            component = text if text.isprintable() else ascii(text)
            rendered = component if rendered == "$" else f"{rendered}.{component}"

        return rendered

    @classmethod
    def _from_segments(cls, context: str | None, segments: tuple[str | int, ...]) -> Self:
        address = cls(context=context)
        object.__setattr__(address, "_segments", segments)
        return address


JSON_ROOT: Address[RawJsonNode] = Address()
