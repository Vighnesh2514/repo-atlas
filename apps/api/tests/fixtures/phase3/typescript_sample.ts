import type { Shape } from "./types";
import { Bar as Baz, type Qux } from "./bar";
import Def, { named } from "./def";

export interface Area {
  compute(): number;
  readonly label: string;
}

export type ID = string | number;

export enum Color {
  Red,
  Green = 2,
}

export abstract class Base<T> implements Area {
  protected value: T;
  abstract compute(): number;
  get label(): string {
    return "base";
  }
}

export class Circle extends Base<number> {
  private static count = 0;
  constructor(public radius: number) {
    super();
  }
  compute(): number {
    return 3.14 * this.radius;
  }
  async load(id: string, opts?: { retry: boolean }): Promise<void> {}
}

export namespace Util {
  export function noop() {}
}
