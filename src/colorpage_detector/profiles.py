"""Detection profiles (docs/specs/colour-pages.md, "Profile registry"). Every profile runs the one rule set in
detect.py, so an entry carries no rule field. An alias is gated on the ground truth of the profile it names."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Profile:
    name: str
    alias_of: str | None = None

    @property
    def truth(self) -> str:
        """The profile whose ground truth gates this one."""
        return self.alias_of or self.name


PROFILES: dict[str, Profile] = {p.name: p for p in (
    Profile("cpi"),
    Profile("zeitfracht"),
    Profile("amazon-pod", alias_of="cpi"),
    Profile("elanders", alias_of="cpi"),
)}
