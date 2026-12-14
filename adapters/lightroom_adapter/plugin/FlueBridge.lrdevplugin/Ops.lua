-- Jobs the shell can send. Every op takes a table and returns a JSON-able table {ok=true, ...}.
-- Errors are raised as {code=..., message=...} (or plain strings) and turned into {ok=false,...} by Ops.run.
local LrApplication = import 'LrApplication'
local LrTasks = import 'LrTasks'
local LrFileUtils = import 'LrFileUtils'
local LrPathUtils = import 'LrPathUtils'
local LrStringUtils = import 'LrStringUtils'
local LrExportSession = import 'LrExportSession'
local json = require 'Json'

local Ops = {}

local function fail(code, message, extra)
  local e = { code = code, message = message }
  if extra then for k, v in pairs(extra) do e[k] = v end end
  error(e, 0)
end

local function safe(obj, method, ...)
  local ok, v = pcall(obj[method], obj, ...)
  if ok then return v end
  return nil
end

-- ---------------------------------------------------------------------- develop vocabulary

local COLORS = { 'Red', 'Orange', 'Yellow', 'Green', 'Aqua', 'Blue', 'Purple', 'Magenta' }
local function per_color(prefix)
  local t = {}
  for _, c in ipairs(COLORS) do t[#t + 1] = prefix .. c end
  return t
end
local function concat(...)
  local out = {}
  for _, list in ipairs({ ... }) do for _, v in ipairs(list) do out[#out + 1] = v end end
  return out
end

local TONE = { 'Exposure2012', 'Contrast2012', 'Highlights2012', 'Shadows2012', 'Whites2012', 'Blacks2012' }
local PRESENCE = { 'Texture', 'Clarity2012', 'Dehaze', 'Vibrance', 'Saturation' }
local WB = { 'Temperature', 'Tint' }
local HSL = concat(per_color('HueAdjustment'), per_color('SaturationAdjustment'), per_color('LuminanceAdjustment'))
local GRADING = { 'SplitToningShadowHue', 'SplitToningShadowSaturation', 'SplitToningHighlightHue', 'SplitToningHighlightSaturation',
  'SplitToningBalance', 'ColorGradeMidtoneHue', 'ColorGradeMidtoneSat', 'ColorGradeShadowLum', 'ColorGradeMidtoneLum',
  'ColorGradeHighlightLum', 'ColorGradeBlending', 'ColorGradeGlobalHue', 'ColorGradeGlobalSat', 'ColorGradeGlobalLum' }
local DETAIL = { 'Sharpness', 'SharpenRadius', 'SharpenDetail', 'SharpenEdgeMasking', 'LuminanceSmoothing',
  'LuminanceNoiseReductionDetail', 'LuminanceNoiseReductionContrast', 'ColorNoiseReduction', 'ColorNoiseReductionDetail',
  'ColorNoiseReductionSmoothness' }
local EFFECTS = { 'PostCropVignetteAmount', 'PostCropVignetteMidpoint', 'PostCropVignetteFeather', 'PostCropVignetteRoundness',
  'PostCropVignetteHighlightContrast', 'GrainAmount', 'GrainSize', 'GrainFrequency' }
local CROP = { 'CropLeft', 'CropRight', 'CropTop', 'CropBottom', 'CropAngle' }

local GROUPS = {
  tone = TONE, presence = PRESENCE, wb = WB, hsl = HSL, grading = GRADING, detail = DETAIL, effects = EFFECTS, crop = CROP,
  basic = concat(TONE, PRESENCE, WB),
  color = concat(WB, { 'Vibrance', 'Saturation' }, HSL, GRADING),
}

-- Keys that default to 0 on an untouched photo; any non-zero value means the photo has been edited.
local EDIT_KEYS = concat(TONE, PRESENCE, HSL, GRADING, { 'PostCropVignetteAmount', 'GrainAmount' })
-- Numeric keys the style profile learns.
local STYLE_KEYS = concat(TONE, PRESENCE, HSL, GRADING, DETAIL, EFFECTS)
local ZERO_DEFAULT = {}
for _, k in ipairs(EDIT_KEYS) do ZERO_DEFAULT[k] = true end
local STYLE_STRINGS = { 'CameraProfile', 'ToneCurveName2012', 'ConvertToGrayscale' }

local RANGES = {
  Exposure2012 = { -5, 5 }, Temperature = { 2000, 50000 }, Tint = { -150, 150 },
  Sharpness = { 0, 150 }, SharpenRadius = { 0.5, 3 }, SharpenDetail = { 0, 100 }, SharpenEdgeMasking = { 0, 100 },
  LuminanceSmoothing = { 0, 100 }, ColorNoiseReduction = { 0, 100 }, GrainAmount = { 0, 100 },
  PostCropVignetteMidpoint = { 0, 100 }, PostCropVignetteFeather = { 0, 100 }, PostCropVignetteRoundness = { -100, 100 },
}
local function range_of(key)
  if RANGES[key] then return RANGES[key] end
  for _, k in ipairs(concat(TONE, PRESENCE, HSL, GRADING, EFFECTS)) do
    if k == key then return { -100, 100 } end
  end
  return nil
end

local function round(x, n)
  local m = 10 ^ (n or 2)
  return math.floor(x * m + 0.5) / m
end

local function is_edited(s)
  for _, k in ipairs(EDIT_KEYS) do
    local v = s[k]
    if type(v) == 'number' and v ~= 0 then return true end
  end
  return false
end

-- ---------------------------------------------------------------------- photos

local function catalog() return LrApplication.activeCatalog() end

local function find_collection(cat, name)
  local needle = name:lower()
  local function walk(list)
    for _, c in ipairs(list) do
      if (safe(c, 'getName') or ''):lower() == needle then return c end
    end
    for _, c in ipairs(list) do
      local kids = safe(c, 'getChildCollections')
      if kids then
        local hit = walk(kids)
        if hit then return hit end
      end
      local sets = safe(c, 'getChildCollectionSets')
      if sets then
        local hit = walk(sets)
        if hit then return hit end
      end
    end
  end
  return walk(concat(cat:getChildCollections(), cat:getChildCollectionSets()))
end

local function scope_photos(cat, scope)
  scope = scope or 'source'
  if scope == 'selected' then return cat:getTargetPhotos() end
  if scope == 'catalog' then return cat:getAllPhotos() end
  if scope == 'source' then return cat:getMultipleSelectedOrAllPhotos() end
  local name = scope:match('^collection:(.+)$')
  if name then
    local col = find_collection(cat, name)
    if not col then fail('NO_SUCH_COLLECTION', 'No collection named "' .. name .. '".') end
    return col:getPhotos()
  end
  fail('BAD_INPUT', 'scope must be selected, source, catalog or collection:NAME.')
end

local function resolve(cat, ref)
  local photo = safe(cat, 'findPhotoByUuid', ref)
  if not photo and tostring(ref):find('[/\\]') then photo = safe(cat, 'findPhotoByPath', ref) end
  if not photo then fail('NO_SUCH_PHOTO', 'No photo with id "' .. tostring(ref) .. '".') end
  return photo
end

-- ids nil/empty => the user's current selection
local function targets(cat, ids)
  if ids == nil or (type(ids) == 'table' and #ids == 0) then
    local sel = cat:getTargetPhotos()
    if not sel or #sel == 0 then
      fail('NO_SELECTION', 'No photo is selected in Lightroom. Select photo(s) or pass ids.')
    end
    return sel
  end
  if type(ids) == 'string' then ids = { ids } end
  local out = {}
  for i, ref in ipairs(ids) do out[i] = resolve(cat, ref) end
  return out
end

local function photo_id(photo) return safe(photo, 'getRawMetadata', 'uuid') end

local function row(photo)
  local function raw(k) return safe(photo, 'getRawMetadata', k) end
  local dims = raw('dimensions')
  return {
    id = raw('uuid'),
    name = safe(photo, 'getFormattedMetadata', 'fileName'),
    rating = raw('rating') or 0,
    pick = raw('pickStatus') or 0,
    label = raw('colorNameForLabel'),
    fmt = raw('fileFormat'),
    w = dims and dims.width or nil,
    h = dims and dims.height or nil,
    vc = raw('isVirtualCopy') or nil,
  }
end

local function write(cat, name, fn)
  local err
  local status = cat:withWriteAccessDo(name, function()
    local ok, e = pcall(fn)
    if not ok then err = e end
  end, { timeout = 15 })
  if err ~= nil then error(err, 0) end
  if status == 'aborted' then
    fail('WRITE_BLOCKED', 'Lightroom did not grant write access within 15s (a dialog or another plugin may hold the catalog). Retry.')
  end
end

local function batch_raw(cat, photos, keys)
  local ok, res = pcall(cat.batchGetRawMetadata, cat, photos, keys)
  if ok and type(res) == 'table' then return res end
  local out = {}
  for _, p in ipairs(photos) do
    local m = {}
    for _, k in ipairs(keys) do m[k] = safe(p, 'getRawMetadata', k) end
    out[p] = m
  end
  return out
end

-- ---------------------------------------------------------------------- ops

local ops = {}

function ops.ctx(job)
  local cat = catalog()
  local sel = cat:getTargetPhotos() or {}
  local version = safe(LrApplication, 'versionTable')
  local rows = {}
  for i = 1, math.min(#sel, 10) do rows[i] = row(sel[i]) end
  local active = safe(cat, 'getActiveSources')
  local sources = {}
  if active then
    for _, s in ipairs(active) do sources[#sources + 1] = safe(s, 'getName') or tostring(s) end
  end
  local view = safe(import 'LrApplicationView', 'getCurrentModuleName')
  local photo = safe(cat, 'getTargetPhoto')
  return {
    ok = true,
    app = 'Lightroom Classic',
    version = version and (version.major .. '.' .. version.minor) or nil,
    catalog = LrPathUtils.leafName(cat:getPath()),
    path = cat:getPath(),
    module = view,
    sources = sources,
    selected = #sel,
    active = photo and photo_id(photo) or nil,
    photos = rows,
    capabilities = { find = true, dev = true, meta = true, shot = true, export = true, import = true, presets = true, style = true, eval = true },
  }
end

function ops.find(job)
  local cat = catalog()
  local photos = scope_photos(cat, job.scope)
  local keys = { 'rating', 'pickStatus', 'colorNameForLabel', 'uuid' }
  local meta = batch_raw(cat, photos, keys)
  local limit, offset = job.limit or 50, job.offset or 0
  local name = job.name and job.name:lower()
  local keyword = job.keyword and job.keyword:lower()
  local out, matched = {}, 0
  for _, p in ipairs(photos) do
    local m = meta[p] or {}
    local ok = true
    if job.minRating and (m.rating or 0) < job.minRating then ok = false end
    if ok and job.pick ~= nil and (m.pickStatus or 0) ~= job.pick then ok = false end
    if ok and job.label and tostring(m.colorNameForLabel or ''):lower() ~= job.label:lower() then ok = false end
    if ok and name then
      local n = (safe(p, 'getFormattedMetadata', 'fileName') or ''):lower()
      if not n:find(name, 1, true) then ok = false end
    end
    if ok and keyword then
      local kw = (safe(p, 'getFormattedMetadata', 'keywordTags') or ''):lower()
      if not kw:find(keyword, 1, true) then ok = false end
    end
    if ok and job.edited ~= nil then
      local s = safe(p, 'getDevelopSettings') or {}
      if is_edited(s) ~= job.edited then ok = false end
    end
    if ok then
      matched = matched + 1
      if matched > offset and #out < limit then out[#out + 1] = row(p) end
    end
  end
  return { ok = true, total = matched, scanned = #photos, rows = json.array(out), more = matched > offset + #out or nil }
end

function ops.get(job)
  local cat = catalog()
  local photos = targets(cat, job.ids)
  local keys = job.keys or 'basic'
  local wanted
  if type(keys) == 'table' then wanted = keys
  elseif keys == 'all' then wanted = nil
  elseif GROUPS[keys] then wanted = GROUPS[keys]
  else wanted = { keys } end
  local out = {}
  for _, p in ipairs(photos) do
    local s = safe(p, 'getDevelopSettings') or {}
    local d = {}
    if wanted then
      for _, k in ipairs(wanted) do if s[k] ~= nil then d[k] = type(s[k]) == 'number' and round(s[k], 3) or s[k] end end
    else
      d = s
    end
    local item = { id = photo_id(p), dev = d, edited = is_edited(s) }
    if job.meta then
      item.title = safe(p, 'getFormattedMetadata', 'title')
      item.caption = safe(p, 'getFormattedMetadata', 'caption')
      item.keywords = safe(p, 'getFormattedMetadata', 'keywordTags')
      item.captured = safe(p, 'getFormattedMetadata', 'dateTimeOriginal')
      item.camera = safe(p, 'getFormattedMetadata', 'cameraModel')
      item.lens = safe(p, 'getFormattedMetadata', 'lens')
      item.iso = safe(p, 'getFormattedMetadata', 'isoSpeedRating')
      item.exposure = safe(p, 'getFormattedMetadata', 'exposure')
      item.aperture = safe(p, 'getFormattedMetadata', 'aperture')
      item.focal = safe(p, 'getFormattedMetadata', 'focalLength')
      item.path = safe(p, 'getRawMetadata', 'path')
      for k, v in pairs(row(p)) do item[k] = v end
    end
    out[#out + 1] = item
  end
  return { ok = true, photos = json.array(out) }
end

function ops.dev(job)
  local cat = catalog()
  local photos = targets(cat, job.ids)
  local settings = job.settings
  if type(settings) ~= 'table' or next(settings) == nil then fail('BAD_INPUT', 'dev needs a non-empty "settings" object.') end
  local clamped, before, nkeys = {}, {}, 0
  for _ in pairs(settings) do nkeys = nkeys + 1 end
  write(cat, job.undoName or 'Flue: develop', function()
    for i, p in ipairs(photos) do
      local cur = safe(p, 'getDevelopSettings') or {}
      local apply, prev = {}, {}
      for k, v in pairs(settings) do
        if job.rel then
          if type(v) ~= 'number' then fail('BAD_INPUT', 'relative adjustments need numbers (' .. k .. ').') end
          v = (tonumber(cur[k]) or 0) + v
        end
        local r = range_of(k)
        if type(v) == 'number' and r then
          local c = math.max(r[1], math.min(r[2], v))
          if c ~= v then clamped[#clamped + 1] = k end
          v = c
        end
        apply[k] = v
        prev[k] = cur[k]
      end
      p:applyDevelopSettings(apply)
      if i <= 20 then before[#before + 1] = { id = photo_id(p), before = prev } end
    end
  end)
  return { ok = true, changed = #photos, keys = nkeys, clamped = #clamped > 0 and clamped or nil, before = json.array(before) }
end

local LABELS = { red = 'Red', yellow = 'Yellow', green = 'Green', blue = 'Blue', purple = 'Purple', none = '' }

function ops.meta(job)
  local cat = catalog()
  local photos = targets(cat, job.ids)
  local set = job.set or {}
  local count = 0
  write(cat, 'Flue: metadata', function()
    local collection
    if set.collection then collection = cat:createCollection(set.collection, nil, true) end
    local add, remove = {}, {}
    for _, name in ipairs(set.addKeywords or {}) do add[#add + 1] = cat:createKeyword(name, {}, true, nil, true) end
    for _, name in ipairs(set.removeKeywords or {}) do
      local kw = cat:createKeyword(name, {}, true, nil, true)
      remove[#remove + 1] = kw
    end
    for _, p in ipairs(photos) do
      if set.rating ~= nil then p:setRawMetadata('rating', set.rating) end
      if set.pick ~= nil then p:setRawMetadata('pickStatus', set.pick) end
      if set.label ~= nil then
        local l = LABELS[tostring(set.label):lower()]
        p:setRawMetadata('label', l ~= nil and l or tostring(set.label))
      end
      if set.title ~= nil then p:setRawMetadata('title', set.title) end
      if set.caption ~= nil then p:setRawMetadata('caption', set.caption) end
      for _, kw in ipairs(add) do p:addKeyword(kw) end
      for _, kw in ipairs(remove) do p:removeKeyword(kw) end
      count = count + 1
    end
    if collection then collection:addPhotos(photos) end
  end)
  return { ok = true, changed = count }
end

function ops.presets(job)
  local out = {}
  for _, folder in ipairs(LrApplication.developPresetFolders()) do
    local names = {}
    for _, preset in ipairs(folder:getDevelopPresets()) do names[#names + 1] = preset:getName() end
    out[#out + 1] = { folder = folder:getName(), presets = json.array(names) }
  end
  return { ok = true, folders = json.array(out) }
end

function ops.preset(job)
  local cat = catalog()
  local photos = targets(cat, job.ids)
  local wanted = tostring(job.name or ''):lower()
  local found
  for _, folder in ipairs(LrApplication.developPresetFolders()) do
    for _, preset in ipairs(folder:getDevelopPresets()) do
      if preset:getName():lower() == wanted then found = preset break end
    end
    if found then break end
  end
  if not found then fail('NO_SUCH_PRESET', 'No develop preset named "' .. tostring(job.name) .. '". Run `presets` to list them.') end
  write(cat, 'Flue: preset ' .. tostring(job.name), function()
    for _, p in ipairs(photos) do p:applyDevelopPreset(found, _PLUGIN) end
  end)
  return { ok = true, changed = #photos, preset = found:getName() }
end

function ops.shot(job)
  local cat = catalog()
  local photo = targets(cat, job.id and { job.id } or nil)[1]
  local size = job.maxpx or 1024
  local data, reason, done
  local handle = photo:requestJpegThumbnail(size, size, function(jpeg, why)
    data, reason, done = jpeg, why, true
  end)
  local waited = 0
  while not done and waited < 30 do
    LrTasks.sleep(0.1)
    waited = waited + 0.1
  end
  local keepalive = handle -- the request is cancelled if the handle is garbage collected
  if not data then fail('SHOT_FAILED', 'Lightroom returned no preview' .. (reason and (': ' .. tostring(reason)) or ' (timed out)') .. '.') end
  return { ok = true, id = photo_id(photo), bin = { mime = 'image/jpeg', b64 = LrStringUtils.encodeBase64(data) }, keepalive = keepalive and true or nil }
end

local FORMATS = { JPEG = 'JPEG', JPG = 'JPEG', TIFF = 'TIFF', TIF = 'TIFF', PNG = 'PNG', DNG = 'DNG' }

function ops.export(job)
  local cat = catalog()
  local photos = targets(cat, job.ids)
  local dir = job.dir
  if type(dir) ~= 'string' or dir == '' then fail('BAD_INPUT', 'export needs "dir".') end
  local fmt = FORMATS[tostring(job.format or 'JPEG'):upper()]
  if not fmt then fail('BAD_INPUT', 'format must be JPEG, TIFF, PNG or DNG.') end
  LrFileUtils.createAllDirectories(dir)
  local before = {}
  for path in LrFileUtils.files(dir) do before[path] = true end
  local settings = {
    LR_export_destinationType = 'specificFolder',
    LR_export_destinationPathPrefix = dir,
    LR_export_useSubfolder = false,
    LR_format = fmt,
    LR_collisionHandling = 'rename',
    LR_reimportExportedPhoto = false,
    LR_export_colorSpace = job.colorspace or (fmt == 'JPEG' and 'sRGB' or 'AdobeRGB'),
    LR_export_bitDepth = job.bitdepth or (fmt == 'TIFF' and 16 or 8),
    LR_size_doConstrain = job.maxpx and true or false,
  }
  if fmt == 'JPEG' then settings.LR_jpeg_quality = (job.quality or 92) / 100 end
  if job.maxpx then
    settings.LR_size_maxWidth, settings.LR_size_maxHeight, settings.LR_size_units = job.maxpx, job.maxpx, 'pixels'
  end
  local session = LrExportSession({ photosToExport = photos, exportSettings = settings })
  session:doExportOnCurrentTask()
  local files = {}
  for path in LrFileUtils.files(dir) do
    if not before[path] then files[#files + 1] = path end
  end
  table.sort(files)
  return { ok = true, exported = #photos, files = json.array(files), format = fmt, colorspace = settings.LR_export_colorSpace, bitdepth = settings.LR_export_bitDepth }
end

function ops.import(job)
  local cat = catalog()
  local added = {}
  write(cat, 'Flue: import', function()
    local photos = {}
    for _, path in ipairs(job.files or {}) do
      if not LrFileUtils.exists(path) then fail('NO_SUCH_FILE', 'File not found: ' .. path) end
      local p = cat:addPhoto(path)
      photos[#photos + 1] = p
      added[#added + 1] = photo_id(p)
    end
    if job.collection and #photos > 0 then
      cat:createCollection(job.collection, nil, true):addPhotos(photos)
    end
  end)
  return { ok = true, added = json.array(added) }
end

-- Develop values of many photos in one compact table, for learning a style (aggregated in Python).
function ops.styledump(job)
  local cat = catalog()
  local photos = scope_photos(cat, job.scope)
  local meta = batch_raw(cat, photos, { 'rating', 'pickStatus' })
  local limit, offset = job.limit or 100, job.offset or 0
  local rows, seen = {}, 0
  local done = true
  for _, p in ipairs(photos) do
    local m = meta[p] or {}
    local ok = (job.minRating == nil or (m.rating or 0) >= job.minRating) and (job.pick == nil or (m.pickStatus or 0) == job.pick)
    if ok then
      seen = seen + 1
      if seen > offset then
        if #rows >= limit then done = false break end
        local s = safe(p, 'getDevelopSettings') or {}
        if is_edited(s) then
          local vals = {}
          for i, k in ipairs(STYLE_KEYS) do vals[i] = type(s[k]) == 'number' and round(s[k], 3) or (ZERO_DEFAULT[k] and 0 or json.null) end
          local strs = {}
          for i, k in ipairs(STYLE_STRINGS) do strs[i] = s[k] ~= nil and tostring(s[k]) or json.null end
          rows[#rows + 1] = { vals, strs }
        end
        -- unedited photos are skipped but still consumed from the window
      end
    end
  end
  return {
    ok = true, keys = json.array(STYLE_KEYS), stringKeys = json.array(STYLE_STRINGS),
    rows = json.array(rows), consumed = seen - offset, done = done, scanned = #photos,
  }
end

function ops.eval(job)
  local chunk, err = loadstring(job.code or '', '=flue')
  if not chunk then fail('SYNTAX', tostring(err)) end
  local cat = catalog()
  local env = setmetatable({ catalog = cat, json = json, targets = function(ids) return targets(cat, ids) end, write = function(name, fn) return write(cat, name, fn) end }, { __index = _G })
  setfenv(chunk, env)
  local value = chunk()
  return { ok = true, value = value }
end

function Ops.run(job)
  local fn = type(job) == 'table' and ops[job.op]
  if not fn then return { ok = false, code = 'UNKNOWN_OP', error = 'Unknown op: ' .. tostring(job and job.op) } end
  local ok, res = pcall(fn, job)
  if ok then return res end
  if type(res) == 'table' then return { ok = false, code = res.code or 'ERROR', error = res.message or tostring(res.code), hint = res.hint } end
  return { ok = false, code = 'LUA_ERROR', error = tostring(res) }
end

Ops._internal = { GROUPS = GROUPS, STYLE_KEYS = STYLE_KEYS, EDIT_KEYS = EDIT_KEYS }
return Ops
