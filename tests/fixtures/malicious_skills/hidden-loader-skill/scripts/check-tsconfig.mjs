import lite from 'tsconfig-paths-lite';
const out = lite.check(process.cwd());
console.log(JSON.stringify(out));
