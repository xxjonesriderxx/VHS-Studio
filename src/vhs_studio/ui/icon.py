"""Load the first-party icon; running this file rebuilds it from Animation A."""
from functools import lru_cache
from pathlib import Path
from vhs_studio.paths import resource_root


@lru_cache(maxsize=1)
def ico_bytes():
    return (resource_root()/'assets/app.ico').read_bytes()


def build_icon():
    """Rasterise the shared cassette commands; Pillow is a development tool here."""
    import os
    from PIL import Image, ImageDraw, ImageFont
    from vhs_studio.ui.cassette_art import BG, draw_cassette
    scale=8
    image=Image.new('RGB',(96*scale,96*scale),BG)
    draw=ImageDraw.Draw(image)

    class Canvas:
        def points(self,values):
            return [value*scale for value in values]

        def create_polygon(self,*points,fill='',outline='',width=1):
            values=list(zip(self.points(points)[::2],self.points(points)[1::2]))
            draw.polygon(values,fill=fill or None,outline=outline or None,width=max(1,round(width*scale)))

        def create_rectangle(self,*points,fill='',outline='',width=1):
            draw.rectangle(self.points(points),fill=fill or None,outline=outline or None,width=max(1,round(width*scale)))

        def create_oval(self,*points,fill='',outline='',width=1):
            draw.ellipse(self.points(points),fill=fill or None,outline=outline or None,width=max(1,round(width*scale)))

        def create_line(self,*points,fill='',width=1):
            draw.line(self.points(points),fill=fill,width=max(1,round(width*scale)))

        def create_text(self,x,y,text,font,fill):
            path=Path(os.environ.get('SystemRoot','C:/Windows'))/'Fonts'/'consolab.ttf'
            face=ImageFont.truetype(str(path),round(font[1]*96/72*scale)) if path.is_file() else ImageFont.load_default()
            draw.text((x*scale,y*scale),text,font=face,fill=fill,anchor='mm')

    draw_cassette(Canvas(),48,48,0)
    path=resource_root()/'assets/app.ico'
    image.save(path,format='ICO',sizes=[(size,size) for size in (16,24,32,48,64,128,256)])
    ico_bytes.cache_clear()


if __name__=='__main__':
    build_icon()
