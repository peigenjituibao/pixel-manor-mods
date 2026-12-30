extends "res://scripts/mods/mod_base.gd"
## 皮肤模组：蓝色大肥鱼（工人皮肤 + 市场商品「大肥鱼皮肤」，10000 金币）。
##
## 安装：把 大肥鱼皮肤v1.0.0.zip 复制到 user://mods/ 后重启，或在「设置 → 模组」刷新并启用。
## 购买：建好市场后在市场购买页购买；成功立即把当前存档全部工人换成该皮肤。
## 存档：拥有时把 owned 与 active 写入存档段 42；读档后 on_load 恢复状态，on_game_ready 按 active 重新应用；旧档无 active 字段时按旧行为（拥有即应用）。
## 界面：激活皮肤时覆盖 UiStyle 头像缓存（工人栏 / 工人面板 / 对话 / 招募 / 餐厅 / 工坊等全部生效），市场卡片与结算区显示各自皮肤头像；工人面板标题条注入「皮肤 ▾」二级菜单（两个皮肤模组共享同一按钮 / 浮层 / 列表，纯模组实现不改本体）。

const SKIN_ID := "blue_fish"
const SKIN_TITLE := "蓝色大肥鱼"
const OFFER_ID := "skin"
const OFFER_NAME := "大肥鱼皮肤"
const OFFER_PRICE := 10000
const OFFER_DESC := "把庄园工人的外观换成蓝色大肥鱼（永久拥有，仅限本存档）。"

## 模型网格：只读素材内联；沿用 CrewModel 的 STEP / PIVOTS 坐标与关节约定（六部件）。
class BlueFishModel:
	extends RefCounted
	## 蓝色大肥鱼 · 仅提供六块共享网格。沿用 CrewModel 的世界坐标和关节，细分格为原格的一半。
	const STEP := 0.04
	const PIVOTS := {
		"torso":Vector3.ZERO, "head":Vector3(0,14,0),
		"arm_l":Vector3(-6,14,0), "arm_r":Vector3(6,14,0),
		"leg_l":Vector3(-2.5,6,0), "leg_r":Vector3(2.5,6,0)
	}
	const PALETTE := [
		"000000", "ffebdd", "ffc7ac", "ff9295", "b9555b", # 肤色
		"10142b", "182247", "243566", "354d8e", "4e6cb4", # 海蓝发束
		"7598dc", "a6d9ff", "1a3169", "3678bb", "68cefa",
		"fffdf6", "e7edf7", "b5c4de", "8297bd", "111324", # 蕾丝
		"202239", "2d304a", "424968", "536080", "5c391f",
		"ae6731", "d4893b", "edac4d", "ffce68", "ffe69b", # 草编
		"16447a", "2074aa", "4ab5ce", "efac37", "ffdc64"
	]
	static var _cache := {}
	var _cells := {}

	static func meshes(_avatar: int = 0) -> Dictionary:
		if _cache.is_empty():
			var model = new()
			for part: String in PIVOTS:
				model._cells.clear()
				match part:
					"head": model._head()
					"torso": model._dress()
					_: model._limb(-1 if part.ends_with("_l") else 1, part.begins_with("arm"))
				_cache[part] = model._mesh()
		return _cache

	func _box(x1:int, y1:int, z1:int, x2:int, y2:int, z2:int, c:int) -> void:
		for x in range(x1, x2+1):
			for y in range(y1, y2+1):
				for z in range(z1, z2+1):
					_cells[Vector3i(x,y,z)] = c


	# 两侧发束用不同弧线，发梢向外卷起。
	func _strand(side:int, y:int, cx:float, cz:float, r:float, depth:float, shade:int) -> void:
		for a in range(floori(cx-r),ceili(cx+r)):
			var u:=(a+0.5-cx)/r
			if absf(u)>1: continue
			var span:=depth*sqrt(1.0-u*u)
			var c:=shade
			if u < -0.55: c-=1
			if u > 0.69: c-=1
			if y in [15,16,24,25,26,35,36,37] and absf(u)<0.48: c+=1
			var x:=a if side>0 else -a-1
			_box(x,y,roundi(cz-span),x,y,roundi(cz+span),c)

	func _locks(low:int, high:int) -> void:
		for s:int in [-1,1]:
			for y in range(low,high):
				var t:=y+0.7*s
				var center:=15.1+1.95*cos((t-20)*0.33)-maxf(0,y-36)*0.32
				var rad:=minf(4.15,1.55+(y-10)*0.4)
				_strand(s,y,center,-3.4,rad,4.3,7 if y>29 else 8)
				_strand(s,y,center-1.0,0.8,rad*0.76,3.2,8 if y>=25 else 9)
				if y in [11,12]:
					_strand(s,y,15.1,1.2,3.05,1.75,9)
				if y<17:
					var cx:=16.0+sqrt(maxf(0,18.0-pow(y-15,2)))
					_strand(s,y,cx,1.6,1.2+(16-y)*0.24,1.7,9)
				if y>=20 and y<38:
					var u:=float(38-y)/18
					_strand(s,y,11.8+4.0*u+1.45*sin(u*7),5.3+u,2.6-1.95*u,2.5-u,8)
				if y in [34,35,36]:
					var a:=17 if s>0 else -21
					_box(a,y,-1,a+3,y,2,16)
				if y==35:
					var a:=19 if s>0 else -21
					_box(a,y,2,a+1,y,3,10)

	func _head() -> void:
		for i in range(-16,16):
			var x:=i+0.5
			var ax:=absf(x)
			for j in range(28,51):
				var y:=j+0.5
				for k in range(-13,14):
					var z:=k+0.5
					var p:=Vector3i(i,j,k)
					var face:=pow(ax/12.65,3.5)+pow(absf(y-39.2)/10.9,2.8)+pow(absf(z-1.6)/10.65,4.1)
					if face<1:
						_cells[p]=1 if y>29.5 else 2
					var cap:=pow(ax/15.3,3.0)+pow(absf(z+0.35)/12.85,3.05)+pow(absf(y-40.0)/13,2.9)
					if cap < 1 and (z<1 or ax>11.6 or y>42.0) and (face>=1 or y>43 or z<0):
						_cells[p]= 6 if j<34 else 7
		_locks(29,46)
		# 刚好露出眉眼的碎刘海
		for i in range(-13,13):
			var x:=i+0.5
			var z:=13-roundi(pow(absf(x)/12,4)*4.2)
			var edge:=42
			if x < -7: edge=40+int((x+13)/2)
			elif x<0: edge=41+int(absf(x+3.8)*0.85)
			elif x<4: edge=39+int(absf(x-1.3)*1.65)
			elif x<9: edge=42+int(absf(x-7)*0.6)
			else: edge=40+int((13-x)*0.8)
			_box(i,edge,z-3,i,46,z,7 if edge>41 else 8)
			_box(i,edge,z,i,edge,z,6)
			if i in [-10,-9,-5,-4,0,1,5,6,10,11]:
				_box(i,44,z,i,44,z,9)
		for s:int in [-1,1]:
			var ox:=3 if s>0 else -10
			_box(ox,35,9,ox+6,39,11,15)
			_box(ox+1,34,11,ox+5,40,12,5)
			_box(ox,36,11,ox+6,40,12,5)
			_box(ox+1,35,12,ox+5,39,12,12)
			_box(ox+1,35,12,ox+5,36,12,13)
			_box(ox+2,34,12,ox+4,35,12,14)
			_box(ox+2,37,12,ox+4,39,12,5)
			_box(ox+1,38,12,ox+2,39,12,15)
			_box(ox+4,36,12,ox+4,36,12,15)
			var lash:=ox+7 if s>0 else ox-1
			_box(lash,39,9,lash,40,12,5)
			var cheek:=7 if s>0 else -10
			_box(cheek,33,8,cheek+2,33,10,3)
		_box(-1,32,10,0,32,11,4)
		_hat()

	func _hat() -> void:
		# 金黄色圆顶草帽，双层帽檐和海蓝缎带。
		for i in range(-22,22):
			for k in range(-21,21):
				var r:=sqrt(pow(i+0.5,2)+pow((k+0.5)*1.075,2))
				if r>21.7: continue
				var y:=48 if r<17 else 47
				if r>20.2: y=46
				_box(i,y-1,k,i,y,k,26 if r>20.2 else 27)
				_cells[Vector3i(i,y,k)]=28 if int(r*0.9)%2==1 else 27
				if r<15.8:
					for h in range(49,60):
						var radius:=15.75-(h-49)*0.24-maxf(h-55,0)*0.84
						if r>=radius: break
						var c:=28 if h%2 else 27
						if h==49: c=25
						if h==50 or h==51: c=30
						if h==52: c=31
						if h==59: c=28
						if h>52 and (i+2*h+3*k)%9==0: c+=1
						_cells[Vector3i(i,h,k)]=c
		# 帽侧缎带结与一朵白色雏菊
		_box(8,50,11,11,53,13,31)
		_box(13,49,7,16,52,10,30)
		_box(11,49,10,14,52,13,32)
		_box(11,48,13,12,54,14,15)
		_box(9,51,13,14,52,14,15)
		_box(10,50,13,13,53,14,15)
		_box(11,51,15,12,52,15,33)

	func _dress() -> void:
		# 长发的下半部跟随躯干，给手臂预留前摆空间。
		for y in range(12,30):
			var w:=13+roundi(1.55*sin((y-14)*0.39))
			for i in range(-w,w):
				var z:=-12+int(pow((i+0.5)/w,2)*5.0)
				if y>13+int(sin(i*0.88)):
					_box(i,y,z,i,y,z+4,6 if y>19 else 7)
		_locks(11,29)
		_box(-3,25,-3,2,30,3,1)
		for i in range(-14,14):
			for k in range(-11,11):
				var x:=i+0.5
				var z:=k+0.5
				var r:=sqrt(x*x+1.42*z*z)
				var pleat:=cos(atan2(x,z)*14)
				var hem:=8 if pleat>0 else 9
				for j in range(hem,28):
					var radius:=7.65+maxf(0,19-j)*0.54+maxf(0,j-24)*0.35
					if j<19: radius+=0.65*pleat
					if r>radius: continue
					var c:=20
					if j<=hem+1: c=16 if pleat>0 else 17
					elif j==hem+2: c=19
					elif j<19: c=21 if pleat>0 else 20
					if j in [19,20]: c=16
					if z>0 and j>=13 and j<20 and absf(x)<7.4-maxf(0.0,15-j)*0.9:
						c=15 if absf(x)<6.2 else 17
					if j>20 and z>0 and absf(x)>3 and absf(x)<6: c=16
					_cells[Vector3i(i,j,k)]=c
		for side:int in [-1,1]:
			for j in range(21,28):
				var a:=4+int((j-21)*0.36)
				var xx:=a if side>0 else -a-1
				_box(xx,j,3,xx,j,5,16)
				if j%2==0: _box(xx+side,j,3,xx+side,j,5,15)
		# 圆角白围裙，中央绣一条朝左游的小蓝鱼。
		for y in range(12,21):
			var width:=7 if y in [14,15,16,17,18] else 6
			if y==12: width=4
			var d:=10
			_box(-width,y,5,width-1,y,d,15)
			if y%2==0:
				for x in [-width-1,width]: _box(x,y,5,x,y,d-1,16)
		for x in [-5,-2,1,4]: _box(x,11,7,x+1,12,9,16)
		var fish:=[
			"0000110000",
			"0011111001",
			"0111111111",
			"0121111110",
			"0111111011",
			"0011110001"
		]
		for j in fish.size():
			for i in 10:
				var ink:=int(fish[j][i])
				if ink: _box(i-5,19-j,10,i-5,19-j,10,9 if ink==1 else 15)
		_box(-6,26,4,5,27,6,15)
		for s:int in [-1,1]:
			var x:=1 if s>0 else -4
			_box(x,24,6,x+2,26,7,19)
			_box(x,24,7,x+2,24,7,22)
		_box(-1,24,7,0,26,8,31)
		_box(-1,22,6,0,22,7,34)
		# 后腰蝴蝶结
		_box(-6,18,-9,5,21,-6,16)
		_box(-2,18,-10,1,21,-8,17)

	func _limb(side:int,arm:bool) -> void:
		if arm:
			for y in range(13,28):
				var mid:=9.7+1.0*sin((y-14)*0.29)-maxf(0,y-24)*0.66
				var z:=2.1+maxf(0,22-y)*0.6
				var r:=3.1 if y<22 else 4.0-maxf(0,y-25)*0.5
				var c:=20 if y>17 else 16
				if y in [16,18]: c=17
				if y in [13,14,15]:
					c=1
					r=2.35 if y>13 else 1.7
				for a in range(4,16):
					for k in range(-3,11):
						if pow(absf(a+0.5-mid)/r,2.7)+pow(absf(k+0.5-z)/r,2.7)<1.0:
							_cells[Vector3i(a if side>0 else -a-1,y,k)]=c
		else:
			var x:=side*5
			_box(x-3,2,-3,x+2,12,3,16)
			_box(x-4,0,-4,x+3,2,4,19)
			_box(x-3,0,5,x+2,2,6,20)
			_box(x-3,3,-4,x+2,3,4,21)
			_box(x-2,3,4,x+1,3,5,16)
			_box(x-3,4,3,x+2,4,4,19)
			_box(x-1,4,5,x,4,5,33)
			_box(x-3,1,6,x-2,1,6,22)

	# 同色相邻面合并。三轴循环，三角形按 Godot 正面顺时针排列。
	func _mesh() -> ArrayMesh:
		var verts := PackedVector3Array()
		var normals := PackedVector3Array()
		var colors := PackedColorArray()
		var idx := PackedInt32Array()
		var axes: Array[Vector3i] = [Vector3i.RIGHT,Vector3i.UP,Vector3i.BACK]
		var palette: Array[Color] = []
		for hex in PALETTE: palette.append(Color(hex))
		for axis in 3:
			for sign_i: int in [-1,1]:
				var n:=axes[axis]*sign_i
				var u:=axes[(axis+1)%3]
				var v:=axes[(axis+2)%3]
				var mask:={}
				for p:Vector3i in _cells:
					if not _cells.has(p+n): mask[p]=_cells[p]
				for p:Vector3i in mask.keys():
					if not mask.has(p): continue
					var c:int=mask[p]
					var w:=1
					var h:=1
					while mask.get(p+u*w,0)==c: w+=1
					while true:
						var full:=true
						for a in w:
							if mask.get(p+u*a+v*h,0)!=c:
								full=false
								break
						if not full: break
						h+=1
					for a in w:
						for b in h: mask.erase(p+u*a+v*b)
					var origin:=p+n if sign_i>0 else p
					var base:=verts.size()
					for corner:Vector3i in [origin,origin+u*w,origin+u*w+v*h,origin+v*h]:
						verts.append(Vector3(corner)*STEP*0.5)
						normals.append(Vector3(n))
						colors.append(palette[c])
					for t:int in ([0,2,1,0,3,2] if sign_i>0 else [0,1,2,0,2,3]): idx.append(base+t)
		var arrays:=[]
		arrays.resize(Mesh.ARRAY_MAX)
		arrays[Mesh.ARRAY_VERTEX]=verts
		arrays[Mesh.ARRAY_NORMAL]=normals
		arrays[Mesh.ARRAY_COLOR]=colors
		arrays[Mesh.ARRAY_INDEX]=idx
		var mesh:=ArrayMesh.new()
		mesh.add_surface_from_arrays(Mesh.PRIMITIVE_TRIANGLES,arrays)
		return mesh

## ----------------------------------------------------------------------------
## 头像 / 工人页面二级菜单 / 存档（全部纯模组实现，不改任何游戏本体文件）。
## ----------------------------------------------------------------------------

const SKIN_ORDER := 20
const OFFER_ICON_FALLBACK := "worker"
const PORTRAIT_PNG_B64 := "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"
const UI_STYLE_PATH := "res://scripts/ui/ui_style.gd"
const REGISTRY_META := "mod_skin_ui_registry"
const DEFAULTS_META := "mod_skin_avatar_defaults"
const AVATAR_SLOT_COUNT := 8
const UI_NODE_BUTTON := "ModSkinButton"
const UI_NODE_OVERLAY := "ModSkinOverlay"
const UI_NODE_OPTIONS := "ModSkinOptions"

var owned := false
var _want_active := false
var _skin_registered := false
var _game_ready_once := false
var _offer_key := ""
var _portrait: ImageTexture = null
var _style_script: Script = null
var _registry_sig := ""
var _ui_panel: Node = null
var _ui_button_ref: WeakRef = null
var _ui_overlay_ref: WeakRef = null
var _ui_creator := false
var _overlay_sig := ""


func setup(p_api) -> void:
	super.setup(p_api)
	var skin_key: String = api.register_worker_skin(SKIN_ID, SKIN_TITLE, Callable(self, "_build_meshes"))
	if skin_key == "":
		api.log("工人皮肤注册失败（%s）" % SKIN_ID)
		return
	_skin_registered = true
	_offer_key = api.register_shop_offer({
		"id": OFFER_ID,
		"name": OFFER_NAME,
		"price": OFFER_PRICE,
		"icon": OFFER_ICON_FALLBACK,
		"desc": OFFER_DESC,
		"stock_fn": func() -> int: return 0 if owned else 1,
		"on_buy": _on_buy,
	})
	if _offer_key == "":
		api.log("商店商品注册失败（%s）" % OFFER_ID)
		_offer_key = "mod:%s:%s" % [str(api.mod_id), OFFER_ID]
	else:
		api.log("已注册工人皮肤 %s 与商店商品 %s（%d 金币）" % [SKIN_ID, _offer_key, OFFER_PRICE])
	api.on("load", _on_load_event)
	var root := _root_node()
	if root != null:
		_ensure_defaults(root)
	_publish_registry()


func _build_meshes() -> Dictionary:
	return BlueFishModel.meshes()


# --- 头像 PNG（base64 内联，运行时解码一次并缓存） ---

func _portrait_texture() -> Texture2D:
	if _portrait != null:
		return _portrait
	var raw := Marshalls.base64_to_raw(PORTRAIT_PNG_B64)
	if raw.is_empty():
		return null
	var img := Image.new()
	if img.load_png_from_buffer(raw) != OK:
		return null
	_portrait = ImageTexture.create_from_image(img)
	return _portrait


# --- 共享注册表 / 默认头像（挂在场景树 root meta 上，两个皮肤模组共用） ---

func _get_meta_or_null(obj, key: String):
	if obj == null or not is_instance_valid(obj):
		return null
	if not obj.has_meta(key):
		return null
	return obj.get_meta(key)


func _root_node() -> Node:
	var loop = Engine.get_main_loop()
	if loop is SceneTree:
		return (loop as SceneTree).root
	return null


func _style() -> Script:
	if _style_script == null:
		_style_script = load(UI_STYLE_PATH) as Script
	return _style_script


func _registry_dict() -> Dictionary:
	var root := _root_node()
	if root == null:
		return {}
	var reg = _get_meta_or_null(root, REGISTRY_META)
	if reg is Dictionary:
		var d: Dictionary = reg
		if not (d.get("skins", null) is Dictionary):
			d["skins"] = {}
		return d
	var fresh := {"skins": {}, "rev": 0}
	root.set_meta(REGISTRY_META, fresh)
	return fresh


func _peek_registry() -> Dictionary:
	var root := _root_node()
	if root == null:
		return {}
	var reg = _get_meta_or_null(root, REGISTRY_META)
	return reg if reg is Dictionary else {}


func _publish_registry() -> void:
	if not _skin_registered:
		return
	var root := _root_node()
	if root == null:
		return
	var tex := _portrait_texture()
	var sig := "%s|%s|%s" % [str(owned), str(_offer_key), str(tex != null)]
	if sig == _registry_sig:
		return
	_registry_sig = sig
	var reg := _registry_dict()
	var skins: Dictionary = reg["skins"]
	skins[SKIN_ID] = {
		"id": SKIN_ID,
		"title": OFFER_NAME,
		"mod_id": str(api.mod_id) if api != null else "",
		"order": SKIN_ORDER,
		"owned": owned,
		"price": OFFER_PRICE,
		"portrait": tex,
	}
	reg["rev"] = int(reg.get("rev", 0)) + 1


func _remove_registry_entry() -> void:
	var root := _root_node()
	if root == null:
		return
	var reg = _get_meta_or_null(root, REGISTRY_META)
	if reg is Dictionary:
		var d: Dictionary = reg
		var skins = d.get("skins", null)
		if skins is Dictionary:
			(skins as Dictionary).erase(SKIN_ID)
			if (skins as Dictionary).is_empty():
				root.remove_meta(REGISTRY_META)
			else:
				d["rev"] = int(d.get("rev", 0)) + 1
		elif root.has_meta(REGISTRY_META):
			root.remove_meta(REGISTRY_META)
	_registry_sig = ""


func _sorted_skin_entries() -> Array:
	var out := []
	var reg := _peek_registry()
	var skins = reg.get("skins", null)
	if not (skins is Dictionary):
		return out
	for id in skins:
		var e = skins[id]
		if e is Dictionary:
			out.append(e)
	out.sort_custom(func(a, b) -> bool:
		var oa := int(a.get("order", 0))
		var ob := int(b.get("order", 0))
		if oa != ob:
			return oa < ob
		return str(a.get("id", "")) < str(b.get("id", "")))
	return out


func _is_default_atlas(tex, style: Script) -> bool:
	return tex is AtlasTexture and (tex as AtlasTexture).atlas == style.CREW_ATLAS


func _make_default_atlas(style: Script, slot: int) -> AtlasTexture:
	var atlas: Texture2D = style.CREW_ATLAS
	var cell := Vector2(atlas.get_size()) / Vector2(4, 2)
	var pos := Vector2(slot % 4, slot / 4) * cell
	var tex := AtlasTexture.new()
	tex.atlas = atlas
	tex.region = Rect2(pos.ceil(), cell.floor())
	tex.filter_clip = true
	return tex


func _ensure_defaults(root: Node) -> Dictionary:
	if root == null:
		return {}
	var existing = _get_meta_or_null(root, DEFAULTS_META)
	if existing is Dictionary and (existing as Dictionary).size() >= AVATAR_SLOT_COUNT:
		return existing
	var style := _style()
	var defaults := {}
	if style == null:
		return defaults
	for i in AVATAR_SLOT_COUNT:
		var tex = style.avatar_texture({"avatar": i})
		if _is_default_atlas(tex, style):
			defaults[i] = tex
		else:
			defaults[i] = _make_default_atlas(style, i)
	root.set_meta(DEFAULTS_META, defaults)
	return defaults


# --- 全局头像覆盖：UiStyle.avatar_texture 按 slot 查静态 _avatar_cache ---

func _expected_avatar_texture(style: Script) -> Texture2D:
	var active := ""
	if api != null:
		active = str(api.active_worker_skin())
	if active == "":
		return null
	var reg := _peek_registry()
	var skins = reg.get("skins", null)
	if skins is Dictionary and (skins as Dictionary).has(active):
		var e = (skins as Dictionary)[active]
		if e is Dictionary:
			var p = (e as Dictionary).get("portrait", null)
			if p is Texture2D:
				return p as Texture2D
	return null


func _sync_avatar_now() -> void:
	var root := _root_node()
	if root == null:
		return
	var style := _style()
	if style == null:
		return
	var defaults := _ensure_defaults(root)
	if defaults.size() < AVATAR_SLOT_COUNT:
		return
	var target := _expected_avatar_texture(style)
	var cache: Dictionary = style._avatar_cache
	var changed := false
	for i in AVATAR_SLOT_COUNT:
		var want: Texture2D = target if target != null else defaults.get(i, defaults.get(0))
		if cache.get(i) != want:
			changed = true
			break
	if not changed:
		return
	for i in AVATAR_SLOT_COUNT:
		cache[i] = target if target != null else defaults.get(i, defaults.get(0))
	_refresh_open_ui()


func _restore_default_avatar_cache() -> void:
	var root := _root_node()
	if root == null:
		return
	var style := _style()
	if style == null:
		return
	var defaults := _ensure_defaults(root)
	if defaults.size() < AVATAR_SLOT_COUNT:
		return
	var cache: Dictionary = style._avatar_cache
	var changed := false
	for i in AVATAR_SLOT_COUNT:
		if cache.get(i) != defaults.get(i):
			changed = true
			break
	if not changed:
		return
	for i in AVATAR_SLOT_COUNT:
		cache[i] = defaults.get(i)
	_refresh_open_ui()


func _refresh_open_ui() -> void:
	if api == null:
		return
	var hud = api.get_system("hud")
	if hud == null or not is_instance_valid(hud):
		return
	var panel = hud.get("worker_panel")
	if panel != null and is_instance_valid(panel):
		_refresh_worker_panel_avatars(panel)
	_sync_sidebar_avatars()


func _refresh_worker_panel_avatars(panel) -> void:
	if panel == null or not is_instance_valid(panel):
		return
	if not bool(panel.get("_built")):
		return
	if not panel.has_method("row_avatar"):
		return
	if api == null:
		return
	var work = api.get_system("work")
	if work == null or not is_instance_valid(work):
		return
	var workers = work.get("workers")
	if not (workers is Array):
		return
	var style := _style()
	if style == null:
		return
	for w in workers:
		if w == null or not is_instance_valid(w):
			continue
		var node = panel.call("row_avatar", w)
		if node == null or not is_instance_valid(node):
			continue
		_assign_avatar_texture(node, style.avatar_texture(w))


func _assign_avatar_texture(node, tex: Texture2D) -> void:
	if node == null or not is_instance_valid(node):
		return
	if node is TextureRect:
		var tr := node as TextureRect
		if tr.texture != tex:
			tr.texture = tex
			tr.texture_filter = CanvasItem.TEXTURE_FILTER_NEAREST
		return
	var has_prop := false
	for p in node.get_property_list():
		if str((p as Dictionary).get("name", "")) == "texture":
			has_prop = true
			break
	if has_prop:
		if node.get("texture") != tex:
			node.set("texture", tex)
			if node is CanvasItem:
				(node as CanvasItem).texture_filter = CanvasItem.TEXTURE_FILTER_NEAREST
			if node.has_method("queue_redraw"):
				node.call("queue_redraw")


func _sync_sidebar_avatars() -> void:
	var root := _root_node()
	if root == null:
		return
	var sidebar = root.find_child("WorkerSidebar", true, false)
	if sidebar == null or not is_instance_valid(sidebar):
		return
	var style := _style()
	var workers = null
	if api != null:
		var work = api.get_system("work")
		if work != null and is_instance_valid(work):
			workers = work.get("workers")
	var first_tex: Texture2D = null
	if workers is Array and not (workers as Array).is_empty():
		var w0 = (workers as Array)[0]
		if w0 != null and is_instance_valid(w0) and style != null:
			first_tex = style.avatar_texture(w0)
	var toggle = sidebar.get("_toggle")
	if toggle != null and is_instance_valid(toggle):
		if sidebar.get("_toggle_avatar_tex") != first_tex:
			sidebar.set("_toggle_avatar_tex", first_tex)
		if toggle is BaseButton and toggle.get("icon") != first_tex:
			toggle.set("icon", first_tex)
	if sidebar.has_method("_refresh"):
		sidebar.call("_refresh")


# --- 市场卡片 / 结算区图标：模组商品各自显示自己的头像（与是否激活无关） ---

func _mod_offer_key() -> String:
	if _offer_key != "":
		return _offer_key
	var mid := str(api.mod_id) if api != null else ""
	return "mod:%s:%s" % [mid, OFFER_ID]


func _sync_market_icons() -> void:
	if api == null:
		return
	var hud = api.get_system("hud")
	if hud == null or not is_instance_valid(hud):
		return
	var mp = hud.get("market_panel")
	if mp == null or not is_instance_valid(mp):
		return
	var tex := _portrait_texture()
	if tex == null:
		return
	var key := _mod_offer_key()
	var rw = mp.get("row_widgets")
	if rw is Dictionary and (rw as Dictionary).has("buy"):
		var buy_map = (rw as Dictionary)["buy"]
		if buy_map is Dictionary and (buy_map as Dictionary).has(key):
			var w = (buy_map as Dictionary)[key]
			if w is Dictionary:
				_apply_market_icon((w as Dictionary).get("icon", null), tex)
	var sel = mp.get("selected")
	if sel is Dictionary and str((sel as Dictionary).get("buy", "")) == key:
		var ck = mp.get("_ck")
		if ck is Dictionary and (ck as Dictionary).has("buy"):
			var ck_buy = (ck as Dictionary)["buy"]
			if ck_buy is Dictionary:
				_apply_market_icon((ck_buy as Dictionary).get("icon", null), tex)


func _apply_market_icon(icon, tex: Texture2D) -> void:
	if icon == null or not is_instance_valid(icon):
		return
	if tex == null:
		return
	var changed := false
	if icon.get("texture") != tex:
		icon.set("texture", tex)
		changed = true
	if icon is CanvasItem and (icon as CanvasItem).texture_filter != CanvasItem.TEXTURE_FILTER_NEAREST:
		(icon as CanvasItem).texture_filter = CanvasItem.TEXTURE_FILTER_NEAREST
		changed = true
	if changed and icon.has_method("queue_redraw"):
		icon.call("queue_redraw")


# --- 工人面板注入：标题条「皮肤 ▾」按钮 + 面板内 ModSkinOverlay 二级菜单 ---

func _overlay_revision() -> String:
	var parts := []
	var reg := _peek_registry()
	var skins = reg.get("skins", null)
	if skins is Dictionary:
		var ids := []
		for id in skins:
			ids.append(str(id))
		ids.sort()
		for id in ids:
			var e = (skins as Dictionary)[id]
			if e is Dictionary:
				parts.append("%s:%s:%s:%s:%s:%s" % [
					id, str((e as Dictionary).get("title", "")),
					str(int((e as Dictionary).get("order", 0))),
					str(bool((e as Dictionary).get("owned", false))),
					str(int((e as Dictionary).get("price", 0))),
					str((e as Dictionary).get("portrait", null) != null)])
	var active := ""
	if api != null:
		active = str(api.active_worker_skin())
	parts.append("active=" + active)
	return "|".join(parts)


func _ensure_shared_ui() -> void:
	if api == null:
		return
	var reg := _peek_registry()
	var skins = reg.get("skins", null)
	if not (skins is Dictionary) or (skins as Dictionary).is_empty():
		_remove_shared_ui_if_creator()
		return
	var hud = api.get_system("hud")
	if hud == null or not is_instance_valid(hud):
		return
	var panel = hud.get("worker_panel")
	if panel == null or not is_instance_valid(panel):
		return
	if not bool(panel.get("_built")):
		return
	if _ui_panel == panel and _ui_button_ref != null and _ui_overlay_ref != null:
		var existing_btn = _ui_button_ref.get_ref()
		var existing_ov = _ui_overlay_ref.get_ref()
		if existing_btn != null and is_instance_valid(existing_btn) \
				and existing_ov != null and is_instance_valid(existing_ov) \
				and panel.is_ancestor_of(existing_btn) and panel.is_ancestor_of(existing_ov):
			return
	var btn = panel.find_child(UI_NODE_BUTTON, true, false)
	var ov = panel.find_child(UI_NODE_OVERLAY, true, false)
	if btn != null and is_instance_valid(btn) and ov != null and is_instance_valid(ov):
		_ui_panel = panel
		_ui_button_ref = weakref(btn)
		_ui_overlay_ref = weakref(ov)
		_ui_creator = str(btn.get_meta("mod_skin_creator", "")) == str(api.mod_id) \
			and str(ov.get_meta("mod_skin_creator", "")) == str(api.mod_id)
		return
	# 不完整残留（正常不会出现）：清理后重建
	if btn != null and is_instance_valid(btn):
		_discard_node(btn)
	if ov != null and is_instance_valid(ov):
		_discard_node(ov)
	_create_shared_ui(panel)


func _discard_node(node) -> void:
	if node == null or not is_instance_valid(node):
		return
	var parent = node.get_parent()
	if parent != null:
		parent.remove_child(node)
	node.queue_free()


func _create_shared_ui(panel) -> void:
	var style := _style()
	if style == null:
		return
	var creator := str(api.mod_id) if api != null else ""
	var title_label = panel.get("title")
	if title_label == null or not is_instance_valid(title_label):
		return
	var header = title_label.get_parent()
	if header == null or not is_instance_valid(header):
		return
	var btn: Button = style.header_button("皮肤 ▾", style.FS_CAPTION, 32)
	btn.name = UI_NODE_BUTTON
	btn.tooltip_text = "选择工人皮肤：已拥有的可随时切换；未拥有的可到市场「购买」页花金币买下"
	btn.set_meta("mod_skin_creator", creator)
	var recruit = panel.get("_recruit_button")
	var insert_at: int = header.get_child_count()
	if recruit != null and is_instance_valid(recruit):
		for i in header.get_child_count():
			if header.get_child(i) == recruit:
				insert_at = i
				break
	else:
		insert_at = mini(2, header.get_child_count())
	header.add_child(btn)
	header.move_child(btn, insert_at)
	if panel.get_child_count() == 0:
		_discard_node(btn)
		return
	var paper = panel.get_child(0)
	var overlay := _build_overlay(paper, style)
	overlay.set_meta("mod_skin_creator", creator)
	btn.pressed.connect(_on_skin_button_pressed)
	_ui_panel = panel
	_ui_button_ref = weakref(btn)
	_ui_overlay_ref = weakref(overlay)
	_ui_creator = true
	_overlay_sig = ""


func _build_overlay(paper, style: Script) -> Control:
	var overlay := Control.new()
	overlay.name = UI_NODE_OVERLAY
	overlay.visible = false
	overlay.mouse_filter = Control.MOUSE_FILTER_STOP
	overlay.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	var dim := ColorRect.new()
	dim.name = "Dim"
	dim.color = Color(0.05, 0.08, 0.1, 0.45)
	dim.mouse_filter = Control.MOUSE_FILTER_STOP
	dim.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	dim.gui_input.connect(_on_overlay_dim_input.bind(dim))
	overlay.add_child(dim)
	var center := CenterContainer.new()
	center.name = "Center"
	center.mouse_filter = Control.MOUSE_FILTER_IGNORE
	center.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	overlay.add_child(center)
	var paper_panel := PanelContainer.new()
	paper_panel.name = "Paper"
	paper_panel.mouse_filter = Control.MOUSE_FILTER_STOP
	paper_panel.custom_minimum_size.x = 440
	paper_panel.add_theme_stylebox_override("panel", style.paper_panel_box())
	center.add_child(paper_panel)
	var body := VBoxContainer.new()
	body.add_theme_constant_override("separation", style.S3)
	var margin: MarginContainer = style.paper_margin(body)
	paper_panel.add_child(margin)
	var head := HBoxContainer.new()
	head.add_theme_constant_override("separation", style.S2)
	head.add_child(style.label("选择工人皮肤", style.FS_SECTION, style.TEXT_1,
		HORIZONTAL_ALIGNMENT_LEFT, true))
	head.add_child(style.spacer())
	var close_x: Button = style.close_button()
	close_x.name = "ModSkinClose"
	close_x.pressed.connect(_close_overlay)
	head.add_child(close_x)
	body.add_child(head)
	var desc: Label = style.caption(
		"选择已拥有的皮肤即可立即切换全部工人头像与外观；未拥有的皮肤可到市场「购买」页花金币买下。",
		style.TEXT_2)
	desc.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	desc.custom_minimum_size.x = 360
	body.add_child(desc)
	var options := VBoxContainer.new()
	options.name = UI_NODE_OPTIONS
	options.add_theme_constant_override("separation", style.S2)
	body.add_child(options)
	var foot := HBoxContainer.new()
	foot.add_theme_constant_override("separation", style.S2)
	foot.add_child(style.spacer())
	var close_bottom: Button = style.button("关闭", style.FS_BODY, 40)
	close_bottom.name = "ModSkinCloseBottom"
	close_bottom.pressed.connect(_close_overlay)
	foot.add_child(close_bottom)
	body.add_child(foot)
	paper.add_child(overlay)
	return overlay


func _on_skin_button_pressed() -> void:
	var ov = _ui_overlay_ref.get_ref() if _ui_overlay_ref != null else null
	if ov == null or not is_instance_valid(ov):
		if api == null:
			return
		var hud = api.get_system("hud")
		var panel = hud.get("worker_panel") if hud != null and is_instance_valid(hud) else null
		if panel == null or not is_instance_valid(panel):
			return
		ov = panel.find_child(UI_NODE_OVERLAY, true, false)
		if ov == null or not is_instance_valid(ov):
			return
		_ui_overlay_ref = weakref(ov)
	_populate_overlay(ov)
	ov.visible = true


func _close_overlay() -> void:
	var ov = _ui_overlay_ref.get_ref() if _ui_overlay_ref != null else null
	if ov != null and is_instance_valid(ov):
		ov.visible = false


func _on_overlay_dim_input(event, dim: Control) -> void:
	if event is InputEventMouseButton:
		var mb := event as InputEventMouseButton
		if mb.pressed and mb.button_index == MOUSE_BUTTON_LEFT:
			_close_overlay()
			if dim != null and is_instance_valid(dim):
				dim.accept_event()


func _sync_overlay_if_visible() -> void:
	if not _ui_creator:
		return
	var ov = _ui_overlay_ref.get_ref() if _ui_overlay_ref != null else null
	if ov == null or not is_instance_valid(ov):
		return
	if not (ov is Control) or not (ov as Control).visible:
		return
	var sig := _overlay_revision()
	if sig != _overlay_sig:
		_populate_overlay(ov)


func _populate_overlay(overlay) -> void:
	if overlay == null or not is_instance_valid(overlay):
		return
	var style := _style()
	if style == null:
		return
	var options = overlay.find_child(UI_NODE_OPTIONS, true, false)
	if options == null or not is_instance_valid(options):
		return
	for c in options.get_children():
		options.remove_child(c)
		c.queue_free()
	var active := ""
	if api != null:
		active = str(api.active_worker_skin())
	# 1) 默认外观（总有、可用）
	var def_btn: Button
	if active == "":
		def_btn = style.header_button("✓ 默认外观（使用中）", style.FS_BODY, 40)
	else:
		def_btn = style.button("默认外观", style.FS_BODY, 40)
	def_btn.name = "ModSkinOption_default"
	def_btn.set_meta("skin_id", "")
	def_btn.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	def_btn.tooltip_text = "使用每名工人各自的 8 款默认农夫头像与默认工人外观"
	def_btn.pressed.connect(_on_skin_option_pressed.bind(""))
	options.add_child(def_btn)
	_decorate_option_icon(def_btn, style.icon(OFFER_ICON_FALLBACK))
	# 2) 共享注册表里的模组皮肤（按 order / id 排序）
	for e in _sorted_skin_entries():
		var skin_id := str((e as Dictionary).get("id", ""))
		if skin_id == "":
			continue
		var title := str((e as Dictionary).get("title", skin_id))
		var is_owned := bool((e as Dictionary).get("owned", false))
		var price := int((e as Dictionary).get("price", 0))
		var opt: Button
		if not is_owned:
			opt = style.button("%s（未拥有 · 市场 %d 金）" % [title, price], style.FS_BODY, 40)
			opt.disabled = true
			opt.tooltip_text = "尚未拥有：到市场「购买」页花 %d 金币买下后即可选择" % price
		elif active == skin_id:
			opt = style.header_button("✓ %s（使用中）" % title, style.FS_BODY, 40)
			opt.tooltip_text = "当前正在使用该皮肤"
		else:
			opt = style.button(title, style.FS_BODY, 40)
			opt.tooltip_text = "点击切换为该皮肤"
		opt.name = "ModSkinOption_%s" % skin_id
		opt.set_meta("skin_id", skin_id)
		opt.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		if not opt.disabled:
			opt.pressed.connect(_on_skin_option_pressed.bind(skin_id))
		options.add_child(opt)
		var portrait = (e as Dictionary).get("portrait", null)
		_decorate_option_icon(opt, portrait if portrait is Texture2D else null)
	_overlay_sig = _overlay_revision()


func _decorate_option_icon(b: Button, tex: Texture2D) -> void:
	if b == null or not is_instance_valid(b) or tex == null:
		return
	for state in ["normal", "hover", "pressed", "disabled"]:
		var sb: StyleBox = b.get_theme_stylebox(state)
		if sb != null:
			sb = sb.duplicate()
			sb.content_margin_left = 52.0
			b.add_theme_stylebox_override(state, sb)
	var tr := TextureRect.new()
	tr.name = "OptionIcon"
	tr.texture = tex
	tr.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
	tr.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_CENTERED
	tr.texture_filter = CanvasItem.TEXTURE_FILTER_NEAREST
	tr.mouse_filter = Control.MOUSE_FILTER_IGNORE
	tr.anchor_left = 0.0
	tr.anchor_top = 0.5
	tr.anchor_right = 0.0
	tr.anchor_bottom = 0.5
	tr.offset_left = 8.0
	tr.offset_top = -18.0
	tr.offset_right = 44.0
	tr.offset_bottom = 18.0
	b.add_child(tr)


func _on_skin_option_pressed(skin_id: String) -> void:
	if api == null:
		return
	if skin_id == "":
		api.clear_worker_skin()
	else:
		api.set_worker_skin(skin_id)
	_close_overlay()
	_sync_avatar_now()
	_refresh_open_ui()


func _remove_shared_ui_if_creator() -> void:
	if api == null:
		return
	var hud = api.get_system("hud")
	if hud == null or not is_instance_valid(hud):
		return
	var panel = hud.get("worker_panel")
	if panel == null or not is_instance_valid(panel):
		return
	for node_name in [UI_NODE_OVERLAY, UI_NODE_BUTTON]:
		var n = panel.find_child(node_name, true, false)
		if n == null or not is_instance_valid(n):
			continue
		if str(n.get_meta("mod_skin_creator", "")) != str(api.mod_id):
			continue
		_discard_node(n)
	if _ui_panel == panel:
		_ui_panel = null
		_ui_button_ref = null
		_ui_overlay_ref = null
		_ui_creator = false
		_overlay_sig = ""


# --- 生命周期回调 ---

func _on_buy() -> Dictionary:
	var prev_owned := owned
	var prev_want := _want_active
	owned = true
	_want_active = true
	if not api.set_worker_skin(SKIN_ID):
		owned = prev_owned
		_want_active = prev_want
		_publish_registry()
		return {"ok": false, "reason": "皮肤激活失败"}
	_publish_registry()
	_sync_avatar_now()
	_sync_overlay_if_visible()
	return {"ok": true, "reason": ""}


func on_game_start(info: Dictionary) -> void:
	if bool(info.get("new_game", false)):
		owned = false
		_want_active = false
		if api != null and api.active_worker_skin() == SKIN_ID:
			api.clear_worker_skin()
		_publish_registry()
		_sync_avatar_now()


func on_game_ready(_info: Dictionary) -> void:
	_game_ready_once = true
	if owned and _skin_registered and _want_active:
		api.set_worker_skin(SKIN_ID)
	_sync_avatar_now()


func _on_load_event(payload) -> void:
	# 游戏内读档（on_game_ready 已经发生过的会话）：同步本存档的 owned / active 并应用或清理皮肤。
	# 首次开局读档由 on_load 恢复状态、随后 on_game_ready 应用，不在这里重复。
	if not _game_ready_once:
		return
	var data = {}
	if payload is Dictionary and (payload as Dictionary).has(api.mod_id):
		data = (payload as Dictionary).get(api.mod_id, {})
	owned = false
	_want_active = false
	if data is Dictionary:
		var d: Dictionary = data
		owned = bool(d.get("owned", false))
		if d.has("active"):
			_want_active = bool(d.get("active", false))
		else:
			_want_active = owned
	_publish_registry()
	if owned and _want_active and _skin_registered:
		api.set_worker_skin(SKIN_ID)
	elif (not _want_active) and api.active_worker_skin() == SKIN_ID:
		api.clear_worker_skin()
	_sync_avatar_now()


func on_save() -> Dictionary:
	if owned:
		var active := false
		if api != null:
			active = str(api.active_worker_skin()) == SKIN_ID
		return {"owned": true, "active": active}
	return {}


func on_load(data) -> void:
	owned = false
	_want_active = false
	if data is Dictionary:
		var d: Dictionary = data
		owned = bool(d.get("owned", false))
		if d.has("active"):
			_want_active = bool(d.get("active", false))
		else:
			_want_active = owned
	_publish_registry()
	_sync_avatar_now()


func on_tick(_delta: float) -> void:
	if not _skin_registered:
		return
	_publish_registry()
	_sync_avatar_now()
	_ensure_shared_ui()
	_sync_market_icons()
	_sync_overlay_if_visible()


func on_unload() -> void:
	var active := ""
	if api != null and is_instance_valid(api):
		active = str(api.active_worker_skin())
	_remove_registry_entry()
	_remove_shared_ui_if_creator()
	if active == "" or active == SKIN_ID:
		_restore_default_avatar_cache()
	else:
		_sync_avatar_now()
