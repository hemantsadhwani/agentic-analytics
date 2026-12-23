# console-kit

The look and the screen parts that every console shares: colours, light and dark mode, buttons,
cards, tables, charts, the page frame, the steps of a run, and the reader for a live event stream.

It holds no product words, no addresses and no data types of one product.

## Use it in this repo
`web/` finds it through npm workspaces: `import { Button } from "@agentic/console-kit/button"`.

## Use it in another repo
```
npm pack -w packages/console-kit          # in web/, writes agentic-console-kit-<version>.tgz
npm install ./vendor/agentic-console-kit-<version>.tgz     # in the other console
```
The other console imports `@agentic/console-kit/theme.css` in its stylesheet and adds an `@source`
line for `node_modules/@agentic/console-kit/src`, so Tailwind sees the classes used here.

Change a part here, raise the version, pack it again. Never edit the unpacked copy.
