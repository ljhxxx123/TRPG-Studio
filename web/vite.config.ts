import {defineConfig} from "vite";
export default defineConfig({server:{proxy:{"/api":"http://127.0.0.1:8765","/assets":"http://127.0.0.1:8765","/ws":{target:"ws://127.0.0.1:8765",ws:true}}},build:{assetsDir:"ui"}});
