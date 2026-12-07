"""功能：按时刻拼接视频帧；参数out_dir、per_sheet、columns、cell_width默认4格2列480宽。
实现：单类步骤由视频流水线装配，不独立启动服务。
"""
import math
from pathlib import Path


class ContactSheetBuilder:
    """把连续几帧拼成一张大图，并在每格左上角标注时间。"""

    def __init__(self, out_dir, per_sheet=4, columns=2, cell_width=480):
        """out_dir：拼图目录；per_sheet：每张拼几张；columns：每行几格。"""
        self.out_dir = Path(out_dir)
        self.per_sheet = max(1, int(per_sheet))
        self.columns = max(1, int(columns))
        self.cell_width = int(cell_width)

    def build(self, frames):
        """frames为(时间秒,图片路径)列表；输出含路径、原帧和时间范围的拼图列表。"""
        from PIL import Image, ImageDraw

        self.out_dir.mkdir(parents=True, exist_ok=True)
        sheets = []
        for index in range(0, len(frames), self.per_sheet):
            group = frames[index:index + self.per_sheet]
            cells = []
            for moment, path in group:
                image = Image.open(path).convert("RGB")
                ratio = self.cell_width / image.width
                image = image.resize((self.cell_width, max(1, int(image.height * ratio))), Image.LANCZOS)
                draw = ImageDraw.Draw(image)
                label = f"t={moment:.1f}s"
                draw.rectangle([(0, 0), (len(label) * 7 + 8, 18)], fill=(0, 0, 0))
                draw.text((4, 3), label, fill=(255, 255, 255))
                cells.append(image)
            cell_h = max(item.height for item in cells)
            rows = math.ceil(len(cells) / self.columns)
            canvas = Image.new("RGB", (self.cell_width * self.columns, cell_h * rows), (20, 20, 20))
            for position, image in enumerate(cells):
                row, column = divmod(position, self.columns)
                canvas.paste(image, (column * self.cell_width, row * cell_h))
            path = self.out_dir / f"sheet-{index // self.per_sheet + 1:02d}.jpg"
            canvas.save(path, "JPEG", quality=85)
            times = [moment for moment, _ in group]
            sheets.append({"path": str(path), "frames": group,
                           "range": f"{min(times):.1f}s–{max(times):.1f}s"})
        print(f"[拼图] {len(frames)} 帧 → {len(sheets)} 张拼图（每张 {self.per_sheet} 帧）", flush=True)
        return sheets
