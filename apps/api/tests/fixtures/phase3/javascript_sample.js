import React, { useState as useS, useEffect } from "react";
import * as path from "node:path";
import helper from "./utils.js";
import "./styles.css";
export { shared as renamed } from "./shared";
export * from "./constants";

export const ANSWER = 42;

export default function main(a, b = 1, ...rest) {
  function nested(x) {
    return x;
  }
  return nested(a) + b;
}

const arrow = async (value) => value * 2;

export class Widget extends Base {
  static create() {
    return new Widget();
  }
  #secret() {}
  render(data) {
    return data;
  }
}
