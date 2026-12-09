import { describe, expect, it } from "vitest";
import { direction, formatNumber, formatPct, formatSigned, formatUsd, formatCompact } from "./format";

describe("format (no rounding, no arithmetic)", () => {
  it("adds thousands separators only", () => {
    expect(formatNumber(668241.53)).toBe("668,241.53");
    expect(formatNumber(6137317.9)).toBe("6,137,317.9");
    expect(formatNumber(-862988.86)).toBe("-862,988.86");
    expect(formatNumber(100)).toBe("100");
    expect(formatNumber(0)).toBe("0");
  });
  it("leaves strings, null and huge numbers as sent", () => {
    expect(formatNumber("2013")).toBe("2013");
    expect(formatNumber(null)).toBe("");
    expect(formatNumber(1e21)).toBe("1e+21");
  });
  it("signs and percents without multiplying", () => {
    expect(formatSigned(862988.86)).toBe("+862,988.86");
    expect(formatPct(16.4)).toBe("+16.4%");
    expect(formatPct(-23.2)).toBe("-23.2%");
    expect(formatPct(0)).toBe("0%");
    expect(formatUsd(0.00025864)).toBe("$0.00025864");
  });
  it("direction", () => {
    expect(direction(1)).toBe("up");
    expect(direction(-1)).toBe("down");
    expect(direction(0)).toBe("flat");
    expect(direction(null)).toBeNull();
  });
  it("compact form for charts and tiles", () => {
    expect(formatCompact(102335515.0384)).toBe("102.3M");
    expect(formatCompact(7473759.1646)).toBe("7.47M");
    expect(formatCompact(15672)).toBe("15.7K");
    expect(formatCompact(49926384.5)).toBe("49.9M");
    expect(formatCompact(940)).toBe("940");
    expect(formatCompact(1000000)).toBe("1M");
    expect(formatCompact(-2500)).toBe("-2.5K");
    expect(formatCompact(0.42)).toBe("0.42");
    expect(formatCompact("Bikes")).toBe("Bikes");
  });
});
