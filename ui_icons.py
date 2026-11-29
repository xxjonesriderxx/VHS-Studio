"""Small consistent icons drawn locally, without font-dependent symbols."""
from PIL import Image, ImageDraw
import customtkinter as ctk
from io import BytesIO
from icon import ico_bytes

def icon(name, color='#d5e4e8', size=(18,18)):
    image=Image.new('RGBA',(72,72))
    draw=ImageDraw.Draw(image)
    if name=='folder':
        draw.line([(10,58),(10,18),(29,18),(35,26),(62,26),(62,58),(10,58)],fill=color,width=5,joint='curve')
        draw.line([(12,35),(61,35)],fill=color,width=4)
    elif name=='ai':
        draw.rounded_rectangle((14,23,58,59),radius=7,outline=color,width=5)
        draw.line((36,13,36,23),fill=color,width=5)
        draw.ellipse((32,7,40,15),fill=color)
        for x in (27,45):
            draw.ellipse((x-3,34,x+3,40),fill=color)
        draw.line((28,49,44,49),fill=color,width=4)
        draw.line((7,35,7,47),fill=color,width=5)
        draw.line((65,35,65,47),fill=color,width=5)
    elif name=='help':
        draw.ellipse((10,10,62,62),outline=color,width=5)
        draw.line([(36,32),(36,51)],fill=color,width=5)
        draw.ellipse((33,21,39,27),fill=color)
    elif name=='cassette':
        image=Image.open(BytesIO(ico_bytes((256,)))).convert('RGBA')
    return ctk.CTkImage(light_image=image,dark_image=image,size=size)


def language_flag(language):
    image=Image.new('RGB',(28,18))
    for y in range(18):
        for x in range(28):
            if language=='de':
                color=('#171717','#dc3030','#f1c44b')[min(2,y//6)]
            else:
                color='#254780'
                if abs(y-x*18/28)<2 or abs(y-(18-x*18/28))<2 or 11<=x<=16 or 6<=y<=11:
                    color='#f5f5f5'
                if 12<=x<=15 or 7<=y<=10:
                    color='#d72f43'
            image.putpixel((x,y),tuple(bytes.fromhex(color[1:])))
    return ctk.CTkImage(light_image=image,dark_image=image,size=(28,18))
