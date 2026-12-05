// Lesson 2: union types, type aliases and narrowing
//
// Run it: node learn/typescript/02-types.ts
//
// Lesson 1 used simple types: string, number, boolean. Real data is messier:
// a season type is one of two exact strings, a team can be missing, and a
// page can be loading, loaded or broken. This lesson is about describing that.

// ---------------------------------------------------------------
// 1. Literal types and unions: "one of these exact values"
// ---------------------------------------------------------------
// `|` means "or". This type allows exactly these three strings and nothing else:

type Position = "G" | "F" | "C";

const lebronPosition: Position = "F";
// const badPosition: Position = "PG";   // ❌ uncomment: "PG" isn't G, F or C

// Your app has these already, as strings in the database:
type SeasonType = "Regular Season" | "Playoffs";
type GameResult = "W" | "L";

// Python's closest equivalent is Literal["G", "F", "C"] from typing.
// The benefit: typos are caught ("Regular season" with a small s is an error),
// and VS Code suggests the allowed values as you type. Try it: type
//   const st: SeasonType = "
// and VS Code lists both options.

console.log(lebronPosition);

// ---------------------------------------------------------------
// 2. Type aliases: giving a type a name
// ---------------------------------------------------------------
// `type Name = ...` names any type, so you can reuse it. Above, `Position`
// is an alias for "G" | "F" | "C".
//
// `type` and `interface` overlap for objects. Both of these work:

interface PlayerA {
  name: string;
  position: Position;
}

type PlayerB = {
  name: string;
  position: Position;
};

// Rule of thumb: use `interface` for object shapes, and `type` for everything
// else (unions, literal values). Only `type` can do unions.

const jokic: PlayerA = { name: "Nikola Jokic", position: "C" };
const curry: PlayerB = { name: "Stephen Curry", position: "G" };
console.log(jokic.name, curry.name);

// You might expect `enum Position { G, F, C }` here. TypeScript has enums, but
// Node can't run them without a build step, and most modern code uses union
// types instead. Your tsconfig flags enums so you don't use them by accident.

// ---------------------------------------------------------------
// 3. Values that might be missing: `| null`
// ---------------------------------------------------------------
// In your database, a free agent has no team (team is NULL). From the API,
// that arrives as null. You say so in the type:

interface Player {
  id: number;
  name: string;
  team: string | null;     // Python: str | None
  position: Position;
  points: number;
}

const players: Player[] = [
  { id: 2544, name: "LeBron James", team: "LAL", position: "F", points: 25 },
  { id: 201939, name: "Stephen Curry", team: "GSW", position: "G", points: 27 },
  { id: 203999, name: "Nikola Jokic", team: "DEN", position: "C", points: 26 },
  { id: 1, name: "Free Agent Guy", team: null, position: "G", points: 8 },
];

// `null` vs `undefined`, which both mean "nothing":
// - null: deliberately empty. What APIs and databases send.
// - undefined: never set. What you get for a missing optional field (`nickname?`).

// ---------------------------------------------------------------
// 4. Narrowing: checking a union to find out which type you have
// ---------------------------------------------------------------
// With `team: string | null`, TypeScript won't let you use string methods
// until you've ruled out null:

function teamLabel(p: Player): string {
  // return p.team.toLowerCase();   // ❌ uncomment: 'p.team' is possibly 'null'

  if (p.team === null) {
    return "FA";                    // here TypeScript knows: team is null
  }
  return p.team.toLowerCase();      // here TypeScript knows: team is a string
}

for (const p of players) {
  console.log(p.name, teamLabel(p));
}

// That's "narrowing": after the `if`, TypeScript narrows `string | null` down
// to `string`. Hover over `p.team` on each line to see the type change.
//
// The short version, from lesson 1: `p.team ?? "FA"`.

// Narrowing works with `typeof` too, for unions of different kinds:
function formatStat(value: number | string): string {
  if (typeof value === "number") {
    return value.toFixed(1);        // number methods allowed: 27 -> "27.0"
  }
  return value.toUpperCase();       // string methods allowed
}

console.log(formatStat(27), formatStat("dnp"));

// And with literal unions, by comparing:
function resultLabel(result: GameResult): string {
  if (result === "W") {
    return "Won";
  }
  return "Lost";                    // TypeScript knows this can only be "L"
}

console.log(resultLabel("W"), resultLabel("L"));

// ---------------------------------------------------------------
// 5. Unions of objects: the pattern React apps use all the time
// ---------------------------------------------------------------
// When a page fetches data, it's in one of three states. Each state has
// different information, and a shared `status` field says which one it is:

type LoadState =
  | { status: "loading" }
  | { status: "error"; message: string }
  | { status: "done"; players: Player[] };

function render(state: LoadState): string {
  switch (state.status) {
    case "loading":
      return "Loading players...";
    case "error":
      return `Something went wrong: ${state.message}`;    // message exists only here
    case "done":
      return `${state.players.length} players loaded`;    // players exists only here
  }
}

console.log(render({ status: "loading" }));
console.log(render({ status: "error", message: "SQL Server is off" }));
console.log(render({ status: "done", players: players }));

// Why this is good: you can't read `state.players` while loading, or forget
// to handle the error. In Streamlit, st.spinner and exceptions did this for you.
// In React, you'll write exactly this kind of switch for every page that loads data.
//
// Try: inside `case "loading":`, type `state.` and see what VS Code suggests.
// Only `status`, because a loading state has nothing else.

// ---------------------------------------------------------------
// Exercises: write your answers below, run the file, fix any red squiggles
// ---------------------------------------------------------------
// 1. Write a type BirthdayPhase with four values: "Before", "On birthday",
//    "After" and "Other". Then write:
//      function phaseFor(daysFromBirthday: number): BirthdayPhase
//    -3 to -1 is "Before", 0 is "On birthday", 1 to 3 is "After",
//    anything else is "Other".
//    Test it: phaseFor(-2) should be "Before", phaseFor(10) should be "Other".
//
// 2. Write function countPosition(list: Player[], position: Position): number
//    that counts the players at that position. countPosition(players, "G")
//    should be 2. Then try calling it with "PG" and read the error.
//
// 3. A game that hasn't been played yet has no result. Write:
//      interface Game { opponent: string; result: GameResult | null; margin: number | null }
//    and function describeGame(g: Game): string that returns "Won by 12 vs BOS",
//    "Lost by 3 vs BOS", or "Not played yet vs BOS".
//
// 4. Add a fourth state to LoadState: { status: "empty" } (loaded, but no
//    players matched). See what error appears in render(), then fix it.
//    Hint: hover over the red underline on `function render`.
