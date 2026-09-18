tags:
links [[0299 Test MOC]]

---
# Week 1 — Optimization basics
[slides](https://example.org)

## Gradient descent <sub>p2–4</sub>

### Update rule <sub>p2</sub>

**Gradient descent** moves the weights against the gradient: $w^{(t+1)} = w^{(t)} - \gamma \nabla \mathcal{L}(w^{(t)})$, where $\gamma > 0$ is the ==step size==. Each step only uses first-order information about the cost.

### Step size <sub>p3–4</sub>

Too large a $\gamma$ makes the iterates overshoot and diverge; too small a $\gamma$ makes progress very slow. For an $L$-smooth convex cost, $\gamma = 1/L$ guarantees a decrease at every step.

## Loss functions <sub>p5</sub>

| Loss | Formula | Outliers |
|---|---|---|
| MSE | $\frac{1}{N}\sum_n e_n^2$ | sensitive |
| MAE | $\frac{1}{N}\sum_n \lvert e_n \rvert$ | robust |

==MSE is not a good loss when outliers are present==, because squaring gives large errors a disproportionate weight; a pricing error of \$100 counts 10 000 times more than one of \$1.

## Additional notes

*(Marked "not exam material" in the deck.)*

Huber loss mixes both behaviours but its threshold is hard to set in practice for most datasets.
