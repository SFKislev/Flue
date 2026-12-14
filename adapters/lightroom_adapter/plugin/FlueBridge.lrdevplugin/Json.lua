-- Minimal JSON encoder/decoder (Lua 5.1 safe). Empty tables encode as {}; use json.array() for [].
local json = {}

-- Sentinel for JSON null inside arrays (a real nil would leave a hole).
json.null = setmetatable({}, { __jsontype = 'null' })

local array_mt = { __jsontype = 'array' }
function json.array(t) return setmetatable(t or {}, array_mt) end

local escapes = { ['"'] = '\\"', ['\\'] = '\\\\', ['\b'] = '\\b', ['\f'] = '\\f', ['\n'] = '\\n', ['\r'] = '\\r', ['\t'] = '\\t' }
local function esc(c) return escapes[c] or string.format('\\u%04x', c:byte()) end

local function is_array(t)
  local mt = getmetatable(t)
  if type(mt) == 'table' and mt.__jsontype == 'array' then return true end
  local n = 0
  for k in pairs(t) do
    if type(k) ~= 'number' or k < 1 or math.floor(k) ~= k then return false end
    n = n + 1
  end
  if n == 0 then return false end
  for i = 1, n do if t[i] == nil then return false end end
  return true
end

local function enc(v, depth)
  local t = type(v)
  if v == nil or v == json.null then return 'null' end
  if t == 'boolean' then return tostring(v) end
  if t == 'number' then
    if v ~= v or v == math.huge or v == -math.huge then return 'null' end
    if v == math.floor(v) and math.abs(v) < 1e15 then return string.format('%d', v) end
    return string.format('%.14g', v)
  end
  if t == 'string' then return '"' .. v:gsub('[%c"\\]', esc) .. '"' end
  if t == 'table' then
    if depth > 40 then return '"<too deep>"' end
    local out = {}
    if is_array(v) then
      for i = 1, #v do out[i] = enc(v[i], depth + 1) end
      return '[' .. table.concat(out, ',') .. ']'
    end
    local keys = {}
    for k in pairs(v) do keys[#keys + 1] = k end
    table.sort(keys, function(a, b) return tostring(a) < tostring(b) end)
    for _, k in ipairs(keys) do
      out[#out + 1] = enc(tostring(k), depth + 1) .. ':' .. enc(v[k], depth + 1)
    end
    return '{' .. table.concat(out, ',') .. '}'
  end
  return enc(tostring(v), depth + 1) -- functions, userdata (photo objects, ...)
end

function json.encode(v) return enc(v, 0) end

local function fail(str, i, msg) error(string.format('JSON %s at position %d', msg, i), 0) end
local function skip(str, i) return str:find('[^ \t\r\n]', i) or (#str + 1) end

local function utf8char(cp)
  if cp < 0x80 then return string.char(cp) end
  if cp < 0x800 then return string.char(0xC0 + math.floor(cp / 64), 0x80 + cp % 64) end
  if cp < 0x10000 then return string.char(0xE0 + math.floor(cp / 4096), 0x80 + math.floor(cp / 64) % 64, 0x80 + cp % 64) end
  return string.char(0xF0 + math.floor(cp / 262144), 0x80 + math.floor(cp / 4096) % 64, 0x80 + math.floor(cp / 64) % 64, 0x80 + cp % 64)
end

local parse

local function parse_string(str, i)
  local out, j = {}, i + 1
  while true do
    local c = str:sub(j, j)
    if c == '' then fail(str, i, 'unterminated string') end
    if c == '"' then return table.concat(out), j + 1 end
    if c == '\\' then
      local n = str:sub(j + 1, j + 1)
      local map = { b = '\b', f = '\f', n = '\n', r = '\r', t = '\t', ['"'] = '"', ['\\'] = '\\', ['/'] = '/' }
      if n == 'u' then
        local hex = str:sub(j + 2, j + 5)
        if not hex:match('^%x%x%x%x$') then fail(str, j, 'bad \\u escape') end
        local cp = tonumber(hex, 16)
        j = j + 6
        if cp >= 0xD800 and cp < 0xDC00 and str:sub(j, j + 1) == '\\u' then
          local lo = tonumber(str:sub(j + 2, j + 5), 16)
          if lo and lo >= 0xDC00 and lo < 0xE000 then
            cp = 0x10000 + (cp - 0xD800) * 1024 + (lo - 0xDC00)
            j = j + 6
          end
        end
        out[#out + 1] = utf8char(cp)
      elseif map[n] then
        out[#out + 1] = map[n]
        j = j + 2
      else
        fail(str, j, 'bad escape')
      end
    else
      local k = str:find('["\\]', j) or (#str + 1)
      out[#out + 1] = str:sub(j, k - 1)
      j = k
    end
  end
end

function parse(str, i)
  i = skip(str, i)
  local c = str:sub(i, i)
  if c == '{' then
    local obj = {}
    i = skip(str, i + 1)
    if str:sub(i, i) == '}' then return obj, i + 1 end
    while true do
      i = skip(str, i)
      if str:sub(i, i) ~= '"' then fail(str, i, 'expected string key') end
      local key
      key, i = parse_string(str, i)
      i = skip(str, i)
      if str:sub(i, i) ~= ':' then fail(str, i, "expected ':'") end
      obj[key], i = parse(str, i + 1)
      i = skip(str, i)
      local d = str:sub(i, i)
      if d == '}' then return obj, i + 1 end
      if d ~= ',' then fail(str, i, "expected ',' or '}'") end
      i = i + 1
    end
  elseif c == '[' then
    local arr, n = setmetatable({}, array_mt), 0
    i = skip(str, i + 1)
    if str:sub(i, i) == ']' then return arr, i + 1 end
    while true do
      local v
      v, i = parse(str, i)
      n = n + 1
      arr[n] = v
      i = skip(str, i)
      local d = str:sub(i, i)
      if d == ']' then return arr, i + 1 end
      if d ~= ',' then fail(str, i, "expected ',' or ']'") end
      i = i + 1
    end
  elseif c == '"' then
    return parse_string(str, i)
  elseif str:sub(i, i + 3) == 'true' then return true, i + 4
  elseif str:sub(i, i + 4) == 'false' then return false, i + 5
  elseif str:sub(i, i + 3) == 'null' then return nil, i + 4
  end
  local num = str:match('^-?%d+%.?%d*[eE]?[+-]?%d*', i)
  if num and #num > 0 and tonumber(num) then return tonumber(num), i + #num end
  fail(str, i, 'unexpected character')
end

function json.decode(str)
  local v, i = parse(str, 1)
  i = skip(str, i)
  if i <= #str then fail(str, i, 'trailing garbage') end
  return v
end

return json
